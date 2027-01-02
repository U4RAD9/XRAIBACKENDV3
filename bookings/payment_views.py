import datetime
import hashlib
import hmac
import json
import logging
from decimal import Decimal, InvalidOperation

import razorpay  # type: ignore
from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from users.models import User
from .models import (
    PaymentTransaction,
    SlotBookingMaster,
    Wallet,
    WalletRecharge,
    WalletTransaction,
)

logger = logging.getLogger(__name__)

ADMIN_ROLES = {'admin', 'superadmin', 'technician admin', 'technician_admin'}


def get_razorpay_client():
    """Build a Razorpay client from configured environment keys, or return None if unconfigured."""
    key_id = (getattr(settings, 'RAZORPAY_KEY_ID', '') or '').strip()
    key_secret = (getattr(settings, 'RAZORPAY_KEY_SECRET', '') or '').strip()
    if not key_id or not key_secret:
        return None
    return razorpay.Client(auth=(key_id, key_secret))


def _verify_captured_with_razorpay_api(client, payment_id, order_id, expected_amount_rupees):
    """
    Ask Razorpay's own server API directly whether payment_id is genuinely captured
    for this order_id and expected amount. Never trusts frontend assertions alone.
    If Razorpay reports the payment as 'authorized' for the exact order and amount,
    captures it server-side via Razorpay's API before confirming.
    """
    try:
        rzp_payment = client.payment.fetch(payment_id)
        if not isinstance(rzp_payment, dict):
            return False, None
        expected_paise = int((Decimal(str(expected_amount_rupees or 0)) * 100).quantize(Decimal('1')))
        rzp_order = str(rzp_payment.get('order_id') or '')
        rzp_amount = int(rzp_payment.get('amount') or 0)
        rzp_status = str(rzp_payment.get('status') or '').strip().lower()

        if rzp_order != str(order_id) or rzp_amount != expected_paise:
            logger.warning(
                'Razorpay payment mismatch for %s: got order=%s amount=%s status=%s, expected order=%s amount=%s',
                payment_id, rzp_order, rzp_amount, rzp_status, order_id, expected_paise,
            )
            return False, rzp_payment

        if rzp_status == 'authorized':
            try:
                captured = client.payment.capture(payment_id, expected_paise)
                if isinstance(captured, dict):
                    rzp_payment = captured
                    rzp_status = str(captured.get('status') or '').strip().lower()
            except Exception as cap_exc:
                logger.warning('Razorpay auto-capture failed for %s: %s', payment_id, cap_exc)
                # Re-fetch in case another request/webhook already captured it
                try:
                    refetched = client.payment.fetch(payment_id)
                    if isinstance(refetched, dict):
                        rzp_payment = refetched
                        rzp_status = str(refetched.get('status') or '').strip().lower()
                except Exception:
                    pass

        return (rzp_status == 'captured'), rzp_payment
    except Exception as exc:
        logger.warning('Razorpay payment.fetch failed for %s: %s', payment_id, exc)
        return False, None


def _mark_booking_failed(order_id, payment_id=None, source='WEBHOOK', raw_payload=None):
    """Idempotently mark a non-Paid SlotBookingMaster and its PaymentTransaction as Failed."""
    with transaction.atomic():
        booking = (
            SlotBookingMaster.objects
            .select_for_update()
            .filter(order_id=order_id)
            .first()
        )
        if booking and str(booking.payment_status or '').strip().lower() != 'paid':
            booking.payment_status = 'Failed'
            if payment_id:
                booking.payment_id = payment_id
            booking.save(update_fields=['payment_status', 'payment_id'])

        tx = (
            PaymentTransaction.objects
            .select_for_update()
            .filter(order_id=order_id)
            .first()
        )
        if tx and tx.status != 'CAPTURED':
            tx.status = 'FAILED'
            if payment_id:
                tx.payment_id = payment_id
            tx.verified_via = _merge_verified_via(tx.verified_via, source)
            if raw_payload is not None:
                tx.raw_payload = raw_payload
            tx.save()
        return booking


def _find_order_payment_outcome(client, order_id, expected_amount_rupees):
    """
    Inspect Razorpay payments for order_id and auto-capture any authorized payment.
    Returns ('captured', payment_dict) | ('failed', payment_dict) | (None, None).
    """
    try:
        payments_resp = client.order.payments(order_id)
        items = (payments_resp or {}).get('items') if isinstance(payments_resp, dict) else []
        expected_amount = Decimal(str(expected_amount_rupees or 0))
        expected_paise = int((expected_amount * 100).quantize(Decimal('1')))
        failed_item = None
        for item in (items or []):
            item_order = str(item.get('order_id') or '')
            item_amount = int(item.get('amount') or 0)
            item_status = str(item.get('status') or '').strip().lower()
            if item_order != str(order_id) or item_amount != expected_paise:
                continue
            if item_status == 'authorized' and item.get('id'):
                try:
                    captured = client.payment.capture(item['id'], expected_paise)
                    if isinstance(captured, dict):
                        item = captured
                        item_status = str(captured.get('status') or '').strip().lower()
                except Exception:
                    pass
            if item_status == 'captured':
                return 'captured', item
            if item_status == 'failed':
                failed_item = item
        if failed_item is not None:
            return 'failed', failed_item
    except Exception as exc:
        logger.debug('Razorpay order.payments sync skipped for %s: %s', order_id, exc)
    return None, None


def _sync_booking_from_razorpay_order(booking):
    """Check Razorpay order payments directly on Razorpay server if booking is still Pending."""
    if not booking or not booking.order_id or str(booking.payment_status or '').strip().lower() == 'paid':
        return booking
    client = get_razorpay_client()
    if client is None:
        return booking
    expected_amount = booking.net_amount if booking.net_amount is not None else (booking.gross_amount or 0)
    outcome, item = _find_order_payment_outcome(client, booking.order_id, expected_amount)
    if outcome == 'captured':
        return _mark_booking_paid(
            order_id=booking.order_id,
            payment_id=item.get('id'),
            source='RAZORPAY_API',
            raw_payload=item,
        ) or booking
    if outcome == 'failed':
        return _mark_booking_failed(
            order_id=booking.order_id,
            payment_id=item.get('id'),
            source='RAZORPAY_API',
            raw_payload=item,
        ) or booking
    return booking


def _sync_pending_recharges_from_razorpay(target_user_id):
    """Sync recent CREATED wallet recharges against Razorpay API for real-time balance updates."""
    cutoff = timezone.now() - datetime.timedelta(minutes=30)
    pending_recharges = list(
        WalletRecharge.objects
        .filter(user_id=target_user_id, status='CREATED', created_at__gte=cutoff)
        .order_by('-created_at')[:3]
    )
    if not pending_recharges:
        return
    client = get_razorpay_client()
    if client is None:
        return
    expire_cutoff = timezone.now() - datetime.timedelta(minutes=15)
    for recharge in pending_recharges:
        outcome, item = _find_order_payment_outcome(client, recharge.order_id, recharge.amount)
        if outcome == 'captured':
            _credit_wallet_for_recharge(
                order_id=recharge.order_id,
                payment_id=item.get('id'),
                source='RAZORPAY_API',
                raw_payload=item,
            )
        elif outcome == 'failed':
            reason = item.get('error_description') or item.get('error_reason') or 'Payment failed'
            with transaction.atomic():
                r_locked = WalletRecharge.objects.select_for_update().filter(id=recharge.id).first()
                if r_locked and r_locked.status == 'CREATED':
                    r_locked.status = 'FAILED'
                    if item.get('id'):
                        r_locked.payment_id = item.get('id')
                    r_locked.failure_reason = str(reason)
                    r_locked.save(update_fields=['status', 'payment_id', 'failure_reason', 'updated_at'])
                tx = PaymentTransaction.objects.select_for_update().filter(order_id=recharge.order_id).first()
                if tx and tx.status != 'CAPTURED':
                    tx.status = 'FAILED'
                    if item.get('id'):
                        tx.payment_id = item.get('id')
                    tx.verified_via = _merge_verified_via(tx.verified_via, 'RAZORPAY_API')
                    tx.raw_payload = item
                    tx.save()
        elif recharge.created_at < expire_cutoff:
            with transaction.atomic():
                r_locked = WalletRecharge.objects.select_for_update().filter(id=recharge.id).first()
                if r_locked and r_locked.status == 'CREATED':
                    r_locked.status = 'EXPIRED'
                    r_locked.save(update_fields=['status', 'updated_at'])
                PaymentTransaction.objects.filter(order_id=recharge.order_id, status='CREATED').update(status='EXPIRED')


def _record_checkout_signature_pending(order_id, payment_id, signature_id, booking=None, raw_payload=None):
    """Persist cryptographically verified payment_id and signature_id even before capture settles."""
    if booking is not None:
        update_fields = []
        if payment_id and booking.payment_id != payment_id:
            booking.payment_id = payment_id
            update_fields.append('payment_id')
        if signature_id and booking.signature_id != signature_id:
            booking.signature_id = signature_id
            update_fields.append('signature_id')
        if update_fields:
            booking.save(update_fields=update_fields)

    tx = PaymentTransaction.objects.filter(order_id=order_id).first()
    if tx:
        if payment_id:
            tx.payment_id = payment_id
        if signature_id:
            tx.signature_id = signature_id
        tx.verified_via = _merge_verified_via(tx.verified_via, 'CHECKOUT')
        if raw_payload is not None:
            tx.raw_payload = raw_payload
        tx.save(update_fields=['payment_id', 'signature_id', 'verified_via', 'raw_payload', 'updated_at'])


def _user_can_pay_booking(booking, user_info):
    """Enforce role and object-level ownership before creating or verifying booking payments."""
    u_type = str(user_info.get('UserType', '')).strip().lower()
    u_id = user_info.get('UserID')
    if not u_id:
        return False
    try:
        u_id_int = int(u_id)
    except (TypeError, ValueError):
        return False

    if u_type in ADMIN_ROLES:
        return True
    if u_type == 'technician':
        return booking.service_provider_id == u_id_int
    if u_type in {'patient', 'partner'}:
        return (
            booking.user_id == u_id_int
            or (booking.patient_id is not None and booking.patient.user_id == u_id_int)
        )
    return False


def _merge_verified_via(current_val, source):
    if not current_val:
        return source
    if current_val == source or current_val == 'BOTH':
        return current_val
    return 'BOTH'


def _mark_booking_paid(order_id, payment_id, signature_id=None, source='CHECKOUT', raw_payload=None):
    """Idempotently mark a SlotBookingMaster and its PaymentTransaction as Paid/Captured."""
    with transaction.atomic():
        booking = (
            SlotBookingMaster.objects
            .select_for_update()
            .filter(order_id=order_id)
            .first()
        )
        if not booking:
            return None

        booking.payment_method = 'ONLINE'
        booking.payment_status = 'Paid'
        if payment_id:
            booking.payment_id = payment_id
        if signature_id:
            booking.signature_id = signature_id
        booking.save(update_fields=['payment_method', 'payment_status', 'payment_id', 'signature_id'])

        tx = (
            PaymentTransaction.objects
            .select_for_update()
            .filter(order_id=order_id)
            .first()
        )
        if tx:
            tx.status = 'CAPTURED'
            if payment_id:
                tx.payment_id = payment_id
            if signature_id:
                tx.signature_id = signature_id
            tx.verified_via = _merge_verified_via(tx.verified_via, source)
            if raw_payload is not None:
                tx.raw_payload = raw_payload
            tx.save()
        else:
            PaymentTransaction.objects.create(
                purpose='BOOKING',
                user=booking.user,
                booking=booking,
                order_id=order_id,
                payment_id=payment_id,
                signature_id=signature_id,
                amount=Decimal(str(booking.net_amount or booking.gross_amount or 0)),
                currency='INR',
                status='CAPTURED',
                verified_via=source,
                raw_payload=raw_payload,
            )

        return booking


def _credit_wallet_for_recharge(order_id, payment_id, signature_id=None, source='CHECKOUT', raw_payload=None):
    """Idempotently mark a WalletRecharge SUCCESS and credit the user's Wallet exactly once."""
    with transaction.atomic():
        recharge = (
            WalletRecharge.objects
            .select_for_update()
            .filter(order_id=order_id)
            .first()
        )
        if not recharge:
            return None, None

        wallet, _ = Wallet.objects.select_for_update().get_or_create(user=recharge.user)

        if recharge.status != 'SUCCESS':
            recharge.status = 'SUCCESS'
            if payment_id:
                recharge.payment_id = payment_id
            if signature_id:
                recharge.signature_id = signature_id
            recharge.save(update_fields=['status', 'payment_id', 'signature_id', 'updated_at'])

            wallet.balance = Decimal(str(wallet.balance)) + Decimal(str(recharge.amount))
            wallet.save(update_fields=['balance', 'updated_at'])

            WalletTransaction.objects.create(
                wallet=wallet,
                user=recharge.user,
                tx_type='CREDIT',
                amount=recharge.amount,
                balance_after=wallet.balance,
                reference_type='RECHARGE',
                recharge=recharge,
                description=f'Wallet recharge via Razorpay ({order_id})',
            )
            logger.info('Wallet credited for user %s: +%s', recharge.user_id, recharge.amount)

        tx = (
            PaymentTransaction.objects
            .select_for_update()
            .filter(order_id=order_id)
            .first()
        )
        if tx:
            tx.status = 'CAPTURED'
            if payment_id:
                tx.payment_id = payment_id
            if signature_id:
                tx.signature_id = signature_id
            tx.verified_via = _merge_verified_via(tx.verified_via, source)
            if raw_payload is not None:
                tx.raw_payload = raw_payload
            tx.save()

        return recharge, wallet


# ------------------------------------------------------------------
# BOOKING ONLINE PAYMENT APIs (Admin, Patient, Technician, Partner)
# ------------------------------------------------------------------

@api_view(['POST'])
def create_order(request):
    user_info = getattr(request, 'user_info', {})
    token_user_id = user_info.get('UserID')
    if not token_user_id:
        return Response({'Success': False, 'Message': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

    booking_id = request.data.get('booking_id')
    if not booking_id:
        return Response({'Success': False, 'Message': 'booking_id is required to create a booking payment order.'}, status=status.HTTP_400_BAD_REQUEST)

    booking = SlotBookingMaster.objects.select_related('patient', 'user').filter(slot_booking_id=booking_id).first()
    if not booking:
        return Response({'Success': False, 'Message': 'Booking not found.'}, status=status.HTTP_404_NOT_FOUND)

    if not _user_can_pay_booking(booking, user_info):
        return Response({'Success': False, 'Message': 'Access denied for this booking.'}, status=status.HTTP_403_FORBIDDEN)

    if str(booking.payment_status or '').strip().lower() == 'paid':
        return Response({'Success': False, 'Message': 'This booking is already paid.'}, status=status.HTTP_400_BAD_REQUEST)

    payable_raw = booking.net_amount if booking.net_amount is not None else booking.gross_amount
    try:
        payable_amount = Decimal(str(payable_raw or 0))
    except (InvalidOperation, TypeError):
        payable_amount = Decimal('0')

    if payable_amount <= 0:
        return Response({'Success': False, 'Message': 'Booking amount must be greater than zero.'}, status=status.HTTP_400_BAD_REQUEST)

    client = get_razorpay_client()
    if client is None:
        return Response(
            {'Success': False, 'Message': 'Razorpay keys are not configured on the server.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    amount_paise = int((payable_amount * 100).quantize(Decimal('1')))
    try:
        order = client.order.create({
            'amount': amount_paise,
            'currency': 'INR',
            'receipt': f'booking_{booking.slot_booking_id}',
            'payment_capture': 1,
            'notes': {
                'purpose': 'BOOKING',
                'booking_id': str(booking.slot_booking_id),
                'user_id': str(token_user_id),
            },
        })

        with transaction.atomic():
            booking.order_id = order['id']
            booking.payment_method = 'ONLINE'
            if str(booking.payment_status or '').strip().lower() not in ('paid',):
                booking.payment_status = 'Pending'
            booking.save(update_fields=['order_id', 'payment_method', 'payment_status'])

            PaymentTransaction.objects.create(
                purpose='BOOKING',
                user_id=token_user_id,
                booking=booking,
                order_id=order['id'],
                amount=payable_amount,
                currency='INR',
                status='CREATED',
            )

        return Response({
            'Success': True,
            'booking_id': booking.slot_booking_id,
            'order_id': order['id'],
            'amount': amount_paise,
            'amount_rupees': float(payable_amount),
            'currency': 'INR',
            'key': settings.RAZORPAY_KEY_ID,
        }, status=status.HTTP_200_OK)
    except Exception as exc:
        logger.exception('Razorpay create_order failed for booking %s', booking_id)
        return Response({'Success': False, 'Message': str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
def verify_payment(request):
    """
    Frontend UX verification only: validates the Razorpay checkout signature,
    but NEVER marks the booking as Paid. Settlement happens strictly via razorpay_webhook.
    """
    user_info = getattr(request, 'user_info', {})
    token_user_id = user_info.get('UserID')
    if not token_user_id:
        return Response({'Success': False, 'Message': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

    order_id = (request.data.get('razorpay_order_id') or '').strip()
    payment_id = (request.data.get('razorpay_payment_id') or '').strip()
    signature = (request.data.get('razorpay_signature') or '').strip()
    booking_id = request.data.get('booking_id')

    if not order_id:
        return Response(
            {'Success': False, 'Message': 'razorpay_order_id is required.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    booking = SlotBookingMaster.objects.select_related('patient', 'user').filter(order_id=order_id).first()
    if not booking and booking_id:
        booking = SlotBookingMaster.objects.select_related('patient', 'user').filter(slot_booking_id=booking_id).first()

    if not booking:
        return Response({'Success': False, 'Message': 'Booking order not found.'}, status=status.HTTP_404_NOT_FOUND)

    if booking_id and str(booking.slot_booking_id) != str(booking_id):
        return Response({'Success': False, 'Message': 'Order does not match the specified booking.'}, status=status.HTTP_400_BAD_REQUEST)

    if not _user_can_pay_booking(booking, user_info):
        return Response({'Success': False, 'Message': 'Access denied for this booking.'}, status=status.HTTP_403_FORBIDDEN)

    tx = PaymentTransaction.objects.filter(order_id=order_id).first()
    if (
        tx
        and tx.status == 'CREATED'
        and not payment_id
        and tx.created_at < timezone.now() - datetime.timedelta(minutes=15)
    ):
        tx.status = 'EXPIRED'
        tx.save(update_fields=['status', 'updated_at'])
        return Response({'Success': False, 'Message': 'Order expired.', 'payment_status': booking.payment_status}, status=status.HTTP_400_BAD_REQUEST)

    if payment_id and signature:
        client = get_razorpay_client()
        if client is None:
            return Response(
                {'Success': False, 'Message': 'Razorpay keys are not configured on the server.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        try:
            client.utility.verify_payment_signature({
                'razorpay_order_id': order_id,
                'razorpay_payment_id': payment_id,
                'razorpay_signature': signature,
            })
        except Exception as sig_err:
            logger.warning('Invalid Razorpay payment signature for order %s: %s', order_id, sig_err)
            return Response({'Success': False, 'Message': 'Invalid payment signature.'}, status=status.HTTP_400_BAD_REQUEST)

        # Confirm capture status directly from Razorpay's own server API (never trust frontend alone)
        expected_amount = booking.net_amount if booking.net_amount is not None else (booking.gross_amount or 0)
        is_captured, rzp_payment = _verify_captured_with_razorpay_api(
            client, payment_id, order_id, expected_amount
        )
        if is_captured:
            if booking.order_id != order_id:
                booking.order_id = order_id
                booking.save(update_fields=['order_id'])
            updated_booking = _mark_booking_paid(
                order_id=order_id,
                payment_id=payment_id,
                signature_id=signature,
                source='CHECKOUT',
                raw_payload=rzp_payment,
            ) or booking
            return Response({
                'Success': True,
                'verified': True,
                'Message': 'Payment confirmed with Razorpay and booking marked Paid.',
                'booking_id': updated_booking.slot_booking_id,
                'order_id': order_id,
                'PaymentID': payment_id,
                'payment_id': payment_id,
                'payment_status': updated_booking.payment_status,
            }, status=status.HTTP_200_OK)

        # Signature was valid; persist audit fields immediately while waiting for capture/webhook
        _record_checkout_signature_pending(
            order_id=order_id,
            payment_id=payment_id,
            signature_id=signature,
            booking=booking,
            raw_payload=rzp_payment,
        )

        booking.refresh_from_db()
        return Response({
            'Success': True,
            'verified': False,
            'ux_verified': True,
            'Message': 'Payment signature verified. Awaiting Razorpay capture confirmation.',
            'booking_id': booking.slot_booking_id,
            'order_id': order_id,
            'payment_status': booking.payment_status,
        }, status=status.HTTP_200_OK)

    booking.refresh_from_db()
    return Response({
        'Success': str(booking.payment_status or '').strip().lower() == 'paid',
        'ux_verified': False,
        'booking_id': booking.slot_booking_id,
        'order_id': order_id,
        'payment_status': booking.payment_status,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
def get_booking_payment_status(request, id):
    user_info = getattr(request, 'user_info', {})
    token_user_id = user_info.get('UserID')
    if not token_user_id:
        return Response({'Success': False, 'Message': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

    booking = SlotBookingMaster.objects.select_related('patient', 'user').filter(slot_booking_id=id).first()
    if not booking:
        return Response({'Success': False, 'Message': 'Booking not found.'}, status=status.HTTP_404_NOT_FOUND)

    if not _user_can_pay_booking(booking, user_info):
        return Response({'Success': False, 'Message': 'Access denied.'}, status=status.HTTP_403_FORBIDDEN)

    if str(booking.payment_status or '').strip().lower() != 'paid' and booking.order_id:
        booking = _sync_booking_from_razorpay_order(booking)

    txs = PaymentTransaction.objects.filter(booking=booking).order_by('-created_at')
    return Response({
        'Success': True,
        'booking_id': booking.slot_booking_id,
        'order_id': booking.order_id,
        'payment_id': booking.payment_id,
        'signature_id': booking.signature_id,
        'payment_method': booking.payment_method,
        'payment_status': booking.payment_status,
        'amount': float(booking.net_amount or booking.gross_amount or 0),
        'transactions': [
            {
                'id': t.id,
                'order_id': t.order_id,
                'payment_id': t.payment_id,
                'amount': float(t.amount),
                'status': t.status,
                'verified_via': t.verified_via,
                'created_at': t.created_at.isoformat(),
            }
            for t in txs
        ],
    }, status=status.HTTP_200_OK)


# ------------------------------------------------------------------
# APP WALLET & RECHARGE APIs
# ------------------------------------------------------------------

@api_view(['POST'])
def create_recharge(request):
    user_info = getattr(request, 'user_info', {})
    token_user_id = user_info.get('UserID')
    u_type = str(user_info.get('UserType', '')).strip().lower()
    if not token_user_id:
        return Response({'Success': False, 'Message': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

    req_user_id = request.data.get('user_id')
    if req_user_id and str(req_user_id) != str(token_user_id) and u_type not in ADMIN_ROLES:
        return Response({'Success': False, 'Message': 'Cannot create a wallet recharge for another user.'}, status=status.HTTP_403_FORBIDDEN)

    target_user_id = req_user_id if (req_user_id and u_type in ADMIN_ROLES) else token_user_id
    user = User.objects.filter(id=target_user_id).first()
    if not user:
        return Response({'Success': False, 'Message': 'User not found.'}, status=status.HTTP_404_NOT_FOUND)

    try:
        amount_dec = Decimal(str(request.data.get('amount') or 0))
    except (InvalidOperation, TypeError):
        return Response({'Success': False, 'Message': 'Invalid recharge amount.'}, status=status.HTTP_400_BAD_REQUEST)

    if amount_dec <= 0 or amount_dec > Decimal('1000000'):
        return Response({'Success': False, 'Message': 'Amount must be between 1 and 1000000.'}, status=status.HTTP_400_BAD_REQUEST)

    client = get_razorpay_client()
    if client is None:
        return Response(
            {'Success': False, 'Message': 'Razorpay keys are not configured on the server.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    amount_paise = int((amount_dec * 100).quantize(Decimal('1')))
    try:
        order = client.order.create({
            'amount': amount_paise,
            'currency': 'INR',
            'receipt': f'wallet_{user.id}_{int(timezone.now().timestamp())}',
            'payment_capture': 1,
            'notes': {
                'purpose': 'RECHARGE',
                'user_id': str(user.id),
            },
        })

        with transaction.atomic():
            recharge = WalletRecharge.objects.create(
                user=user,
                amount=amount_dec,
                currency='INR',
                order_id=order['id'],
                status='CREATED',
            )
            PaymentTransaction.objects.create(
                purpose='RECHARGE',
                user=user,
                recharge=recharge,
                order_id=order['id'],
                amount=amount_dec,
                currency='INR',
                status='CREATED',
            )

        return Response({
            'Success': True,
            'recharge_id': recharge.id,
            'order_id': order['id'],
            'amount': amount_paise,
            'amount_rupees': float(amount_dec),
            'currency': 'INR',
            'key': settings.RAZORPAY_KEY_ID,
        }, status=status.HTTP_200_OK)
    except Exception as exc:
        logger.exception('Razorpay create_recharge failed for user %s', target_user_id)
        return Response({'Success': False, 'Message': str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['POST'])
def verify_recharge(request):
    """
    Frontend UX verification only: validates the Razorpay checkout signature,
    but NEVER marks the recharge SUCCESS or credits Wallet.balance.
    Settlement happens strictly via razorpay_webhook.
    """
    user_info = getattr(request, 'user_info', {})
    token_user_id = user_info.get('UserID')
    u_type = str(user_info.get('UserType', '')).strip().lower()
    if not token_user_id:
        return Response({'Success': False, 'Message': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

    order_id = (request.data.get('razorpay_order_id') or '').strip()
    payment_id = (request.data.get('razorpay_payment_id') or '').strip()
    signature = (request.data.get('razorpay_signature') or '').strip()

    if not order_id:
        return Response({'Success': False, 'Message': 'razorpay_order_id is required.'}, status=status.HTTP_400_BAD_REQUEST)

    recharge = WalletRecharge.objects.filter(order_id=order_id).first()
    if not recharge:
        return Response({'Success': False, 'Message': 'Recharge order not found.'}, status=status.HTTP_404_NOT_FOUND)

    if str(recharge.user_id) != str(token_user_id) and u_type not in ADMIN_ROLES:
        return Response({'Success': False, 'Message': 'Access denied.'}, status=status.HTTP_403_FORBIDDEN)

    if recharge.status == 'CREATED' and recharge.created_at < timezone.now() - datetime.timedelta(minutes=15):
        recharge.status = 'EXPIRED'
        recharge.save(update_fields=['status', 'updated_at'])
        PaymentTransaction.objects.filter(order_id=order_id).update(status='EXPIRED')
        return Response({'Success': False, 'Message': 'Order expired.', 'status': 'EXPIRED'}, status=status.HTTP_400_BAD_REQUEST)

    if payment_id and signature:
        client = get_razorpay_client()
        if client is None:
            return Response(
                {'Success': False, 'Message': 'Razorpay keys are not configured on the server.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        try:
            client.utility.verify_payment_signature({
                'razorpay_order_id': order_id,
                'razorpay_payment_id': payment_id,
                'razorpay_signature': signature,
            })
        except Exception as sig_err:
            logger.warning('Invalid Razorpay recharge signature for order %s: %s', order_id, sig_err)
            return Response({'Success': False, 'Message': 'Invalid payment signature.'}, status=status.HTTP_400_BAD_REQUEST)

        # Confirm capture status directly from Razorpay's own server API before crediting wallet
        is_captured, rzp_payment = _verify_captured_with_razorpay_api(
            client, payment_id, order_id, recharge.amount
        )
        if is_captured:
            recharge, wallet = _credit_wallet_for_recharge(
                order_id=order_id,
                payment_id=payment_id,
                signature_id=signature,
                source='CHECKOUT',
                raw_payload=rzp_payment,
            )
            return Response({
                'Success': True,
                'verified': True,
                'Message': 'Payment confirmed with Razorpay and wallet credited.',
                'order_id': order_id,
                'payment_id': payment_id,
                'status': recharge.status if recharge else 'SUCCESS',
                'wallet_balance': float(wallet.balance) if wallet else 0.0,
            }, status=status.HTTP_200_OK)

        # Signature verified; save audit trail while waiting for capture/webhook
        _record_checkout_signature_pending(
            order_id=order_id,
            payment_id=payment_id,
            signature_id=signature,
            raw_payload=rzp_payment,
        )

        wallet = Wallet.objects.filter(user_id=recharge.user_id).first()
        return Response({
            'Success': True,
            'ux_verified': True,
            'Message': 'Payment signature verified. Wallet will be credited once Razorpay capture confirms.',
            'order_id': order_id,
            'status': recharge.status,
            'wallet_balance': float(wallet.balance) if wallet else 0.0,
        }, status=status.HTTP_200_OK)

    wallet = Wallet.objects.filter(user_id=recharge.user_id).first()
    return Response({
        'Success': recharge.status == 'SUCCESS',
        'ux_verified': False,
        'status': recharge.status,
        'order_id': order_id,
        'wallet_balance': float(wallet.balance) if wallet else 0.0,
    }, status=status.HTTP_200_OK)


@api_view(['POST'])
def pay_booking_with_wallet(request):
    """Deduct booking net_amount from the authenticated user's wallet and mark booking Paid."""
    user_info = getattr(request, 'user_info', {})
    token_user_id = user_info.get('UserID')
    if not token_user_id:
        return Response({'Success': False, 'Message': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

    booking_id = request.data.get('booking_id')
    if not booking_id:
        return Response({'Success': False, 'Message': 'booking_id is required.'}, status=status.HTTP_400_BAD_REQUEST)

    with transaction.atomic():
        booking = (
            SlotBookingMaster.objects
            .select_for_update()
            .select_related('patient', 'user')
            .filter(slot_booking_id=booking_id)
            .first()
        )
        if not booking:
            return Response({'Success': False, 'Message': 'Booking not found.'}, status=status.HTTP_404_NOT_FOUND)

        if not _user_can_pay_booking(booking, user_info):
            return Response({'Success': False, 'Message': 'Access denied for this booking.'}, status=status.HTTP_403_FORBIDDEN)

        if str(booking.payment_status or '').strip().lower() == 'paid':
            return Response({'Success': False, 'Message': 'Booking is already paid.'}, status=status.HTTP_400_BAD_REQUEST)

        payable = Decimal(str(booking.net_amount if booking.net_amount is not None else (booking.gross_amount or 0)))
        if payable <= 0:
            return Response({'Success': False, 'Message': 'Booking amount must be greater than zero.'}, status=status.HTTP_400_BAD_REQUEST)

        wallet, _ = Wallet.objects.select_for_update().get_or_create(user_id=token_user_id)
        current_bal = Decimal(str(wallet.balance))
        if current_bal < payable:
            return Response({
                'Success': False,
                'Message': 'Insufficient wallet balance.',
                'wallet_balance': float(current_bal),
                'required_amount': float(payable),
            }, status=status.HTTP_400_BAD_REQUEST)

        wallet.balance = current_bal - payable
        wallet.save(update_fields=['balance', 'updated_at'])

        booking.payment_method = 'WALLET'
        booking.payment_status = 'Paid'
        booking.save(update_fields=['payment_method', 'payment_status'])

        WalletTransaction.objects.create(
            wallet=wallet,
            user_id=token_user_id,
            tx_type='DEBIT',
            amount=payable,
            balance_after=wallet.balance,
            reference_type='BOOKING_PAYMENT',
            booking=booking,
            description=f'Payment for Booking #{booking.slot_booking_id}',
        )

    return Response({
        'Success': True,
        'Message': 'Booking paid successfully via wallet.',
        'booking_id': booking.slot_booking_id,
        'payment_status': 'Paid',
        'payment_method': 'WALLET',
        'debited_amount': float(payable),
        'wallet_balance': float(wallet.balance),
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
def get_wallet_balance(request, user_id=None):
    user_info = getattr(request, 'user_info', {})
    token_user_id = user_info.get('UserID')
    u_type = str(user_info.get('UserType', '')).strip().lower()
    if not token_user_id:
        return Response({'Success': False, 'Message': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

    target_user_id = user_id or request.query_params.get('user_id') or token_user_id
    if str(target_user_id) != str(token_user_id) and u_type not in ADMIN_ROLES:
        return Response({'Success': False, 'Message': 'Access denied to another user wallet.'}, status=status.HTTP_403_FORBIDDEN)

    _sync_pending_recharges_from_razorpay(target_user_id)

    wallet = Wallet.objects.filter(user_id=target_user_id).first()
    balance = float(wallet.balance) if wallet else 0.0

    txs = WalletTransaction.objects.filter(user_id=target_user_id).order_by('-created_at')[:25]
    recharges = WalletRecharge.objects.filter(user_id=target_user_id).order_by('-created_at')[:25]

    return Response({
        'Success': True,
        'user_id': int(target_user_id),
        'wallet_balance': balance,
        'transactions': [
            {
                'id': t.id,
                'tx_type': t.tx_type,
                'amount': float(t.amount),
                'balance_after': float(t.balance_after),
                'reference_type': t.reference_type,
                'booking_id': t.booking_id,
                'recharge_id': t.recharge_id,
                'description': t.description,
                'created_at': t.created_at.isoformat(),
            }
            for t in txs
        ],
        'recharges': [
            {
                'id': r.id,
                'order_id': r.order_id,
                'payment_id': r.payment_id,
                'amount': float(r.amount),
                'status': r.status,
                'failure_reason': r.failure_reason,
                'created_at': r.created_at.isoformat(),
            }
            for r in recharges
        ],
    }, status=status.HTTP_200_OK)


# ------------------------------------------------------------------
# UNIFIED RAZORPAY WEBHOOK (Bookings + Wallet Recharges)
# ------------------------------------------------------------------

@csrf_exempt
def razorpay_webhook(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'Invalid request method'}, status=405)

    webhook_secret = (getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '') or '').strip()
    if not webhook_secret:
        logger.error('RAZORPAY_WEBHOOK_SECRET is not configured')
        return JsonResponse({'error': 'Webhook secret not configured'}, status=503)

    received_signature = request.headers.get('X-Razorpay-Signature')
    if not received_signature:
        return JsonResponse({'error': 'Missing X-Razorpay-Signature header'}, status=400)

    body = request.body
    generated_signature = hmac.new(
        webhook_secret.encode('utf-8'),
        body,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(generated_signature, str(received_signature)):
        logger.error('Invalid Razorpay webhook signature')
        return JsonResponse({'error': 'Invalid signature'}, status=400)

    try:
        payload = json.loads(body.decode('utf-8'))
        event = payload.get('event')
        payload_data = payload.get('payload') or {}
        payment_entity = (payload_data.get('payment') or {}).get('entity') or {}
        order_entity = (payload_data.get('order') or {}).get('entity') or {}
        order_id = payment_entity.get('order_id') or order_entity.get('id')
        payment_id = payment_entity.get('id')

        if not order_id:
            return JsonResponse({'status': 'ignored', 'reason': 'No order_id in payload'}, status=200)

        if event in ('payment.captured', 'order.paid'):
            booking = _mark_booking_paid(
                order_id=order_id,
                payment_id=payment_id,
                source='WEBHOOK',
                raw_payload=payload,
            )
            if not booking:
                _credit_wallet_for_recharge(
                    order_id=order_id,
                    payment_id=payment_id,
                    source='WEBHOOK',
                    raw_payload=payload,
                )

        elif event == 'payment.failed':
            reason = payment_entity.get('error_description') or payment_entity.get('error_reason') or 'Payment failed'
            _mark_booking_failed(
                order_id=order_id,
                payment_id=payment_id,
                source='WEBHOOK',
                raw_payload=payload,
            )
            with transaction.atomic():
                recharge = WalletRecharge.objects.select_for_update().filter(order_id=order_id).first()
                if recharge and recharge.status != 'SUCCESS':
                    recharge.status = 'FAILED'
                    if payment_id:
                        recharge.payment_id = payment_id
                    recharge.failure_reason = str(reason)
                    recharge.save(update_fields=['status', 'payment_id', 'failure_reason', 'updated_at'])

        return JsonResponse({'status': 'ok'}, status=200)
    except Exception as exc:
        logger.exception('Razorpay webhook processing error')
        return JsonResponse({'error': str(exc)}, status=400)
