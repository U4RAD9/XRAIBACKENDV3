from rest_framework import viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
import json
import base64
import os
import datetime
import uuid
from .models import (
    SlotBookingMaster, SlotBookingDetails, SlotBookingFile,
    PartnerInvoice, PartnerInvoiceLineItem,
    generate_u4rad_invoice_number, amount_to_inr_words
)
from .serializers import (
    SlotBookingMasterSerializer, SlotBookingDetailsSerializer,
    PartnerInvoiceSerializer
)
from patients.sync import sync_patient_records_for_user, sync_booking_instance

ALLOWED_UPLOAD_EXTENSIONS = {'.pdf', '.jpg', '.jpeg', '.png', '.webp', '.dcm'}
MAX_UPLOAD_SIZE = 25 * 1024 * 1024 # 25 MB

def secure_save_file(file_obj, subfolder=''):
    if not file_obj:
        return None, "File is required."
    
    if file_obj.size > MAX_UPLOAD_SIZE:
        return None, "File size exceeds 25MB limit."

    ext = os.path.splitext(file_obj.name or '')[1].lower()
    if not ext and hasattr(file_obj, 'content_type'):
        content_type = str(getattr(file_obj, 'content_type', '')).lower()
        if 'jpeg' in content_type or 'jpg' in content_type:
            ext = '.jpg'
        elif 'png' in content_type:
            ext = '.png'
        elif 'pdf' in content_type:
            ext = '.pdf'
        elif 'webp' in content_type:
            ext = '.webp'

    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        return None, f"File type '{ext}' is not permitted. Allowed: PDF, JPG, PNG, WEBP, DCM."

    safe_filename = f"{uuid.uuid4().hex}{ext}"
    if subfolder:
        safe_filename = os.path.join(subfolder, safe_filename).replace('\\', '/')

    fs = FileSystemStorage()
    saved_name = fs.save(safe_filename, file_obj)
    return saved_name, None

class SlotBookingMasterViewSet(viewsets.ModelViewSet):
    queryset = SlotBookingMaster.objects.all().order_by('-slot_booking_id')
    serializer_class = SlotBookingMasterSerializer

    def get_queryset(self):
        queryset = SlotBookingMaster.objects.all().order_by('-slot_booking_id')
        user_info = getattr(self.request, 'user_info', {})
        user_type = str(user_info.get('UserType', '')).strip().lower()
        logged_in_user_id = user_info.get('UserID')

        if user_type == 'patient':
            if logged_in_user_id:
                from django.db.models import Q
                from users.models import User
                pat_user = User.objects.select_related('user_type').filter(id=logged_in_user_id).first()
                if pat_user:
                    sync_patient_records_for_user(pat_user)
                return queryset.filter(Q(user_id=logged_in_user_id) | Q(patient__user_id=logged_in_user_id))
            return queryset.none()
        elif user_type == 'partner':
            if logged_in_user_id:
                return queryset.filter(user_id=logged_in_user_id)
            return queryset.none()
        elif user_type == 'technician':
            if logged_in_user_id:
                return queryset.filter(service_provider_id=logged_in_user_id)
            return queryset.none()
        elif user_type in ['admin', 'superadmin', 'doctor', 'technician admin', 'technician_admin']:
            return queryset
        else:
            if logged_in_user_id:
                return queryset.filter(user_id=logged_in_user_id)
            return queryset.none()

    def _require_admin_mutation(self):
        from rest_framework.exceptions import PermissionDenied
        user_info = getattr(self.request, 'user_info', {})
        user_type = str(user_info.get('UserType', '')).strip().lower()
        if user_type not in ['admin', 'superadmin', 'technician admin', 'technician_admin']:
            raise PermissionDenied("Administrator privileges required to modify booking records directly.")

    def perform_create(self, serializer):
        self._require_admin_mutation()
        booking = serializer.save()
        sync_booking_instance(booking)

    def perform_update(self, serializer):
        self._require_admin_mutation()
        booking = serializer.save()
        sync_booking_instance(booking)

    def perform_destroy(self, instance):
        self._require_admin_mutation()
        instance.delete()

class SlotBookingDetailsViewSet(viewsets.ModelViewSet):
    queryset = SlotBookingDetails.objects.all().order_by('-slot_booking_det_id')
    serializer_class = SlotBookingDetailsSerializer

    def get_queryset(self):
        queryset = SlotBookingDetails.objects.all().order_by('-slot_booking_det_id')
        user_info = getattr(self.request, 'user_info', {})
        user_type = str(user_info.get('UserType', '')).strip().lower()
        logged_in_user_id = user_info.get('UserID')

        if user_type in ['patient', 'partner']:
            if logged_in_user_id:
                return queryset.filter(slot_booking__user_id=logged_in_user_id)
            return queryset.none()
        elif user_type == 'technician':
            if logged_in_user_id:
                return queryset.filter(slot_booking__service_provider_id=logged_in_user_id)
            return queryset.none()
        elif user_type in ['admin', 'superadmin', 'doctor', 'technician admin', 'technician_admin']:
            return queryset
        else:
            if logged_in_user_id:
                return queryset.filter(slot_booking__user_id=logged_in_user_id)
            return queryset.none()

    def _require_admin_mutation(self):
        from rest_framework.exceptions import PermissionDenied
        user_info = getattr(self.request, 'user_info', {})
        user_type = str(user_info.get('UserType', '')).strip().lower()
        if user_type not in ['admin', 'superadmin', 'technician admin', 'technician_admin']:
            raise PermissionDenied("Administrator privileges required to modify booking service details directly.")

    def perform_create(self, serializer):
        self._require_admin_mutation()
        serializer.save()

    def perform_update(self, serializer):
        self._require_admin_mutation()
        serializer.save()

    def perform_destroy(self, instance):
        self._require_admin_mutation()
        instance.delete()

def _resolve_service_price(service_id, location_id=None, group_id=None):
    """Look up authoritative service price from PriceRateMaster / Location override."""
    price = 1500
    if str(group_id) == '1':
        price = 1000
    elif str(group_id) == '2':
        price = 2500

    try:
        if service_id:
            from price_rate_master.models import PriceRateMaster, PriceRateMasterLocation
            master = PriceRateMaster.objects.filter(service_id=service_id, is_active=True).first()
            if master:
                price = master.price
                if location_id:
                    loc_price = PriceRateMasterLocation.objects.filter(
                        price_rate_master=master,
                        location_id=location_id,
                    ).first()
                    if loc_price:
                        price = loc_price.custom_price
    except Exception as e:
        print(f"Error fetching price: {e}")

    return max(0, int(float(price or 0)))


@api_view(['GET'])
@permission_classes([AllowAny])
def get_price(request):
    location_id = request.query_params.get('location_id')
    service_id = request.query_params.get('service_id')
    group_id = request.query_params.get('group_id')
    price = _resolve_service_price(service_id, location_id=location_id, group_id=group_id)
    return Response({"Price": price}, status=status.HTTP_200_OK)

@api_view(['POST'])
def save_booking(request):
    try:
        from django.utils.html import strip_tags
        data = request.data
        user_info = getattr(request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        logged_in_user_id = user_info.get('UserID')

        if not logged_in_user_id:
            return Response({"Success": False, "Message": "Authentication required to create a booking."}, status=status.HTTP_401_UNAUTHORIZED)

        user_id = data.get('user_id')
        # If logged in as patient or partner, strictly bind to caller's verified user account
        if u_type not in ['admin', 'superadmin', 'technician admin', 'technician_admin']:
            user_id = logged_in_user_id

        location_id = data.get('location_id')
        patient_id = data.get('patient_id')
        date = data.get('date')
        slot_id = data.get('slot_id')
        address = strip_tags(str(data.get('address') or '')).strip() if data.get('address') is not None else None
        amount = data.get('amount')
        
        payment_method = data.get('payment_method')
        # Server-side enforcement: Customer bookings must always initialize with 'Pending' payment status
        if u_type in ['admin', 'superadmin']:
            payment_status = data.get('payment_status', 'Pending')
        else:
            payment_status = 'Pending'

        services = data.get('services', [])
        consent_given = bool(data.get('consent_given', False))
        
        # Calculate amount if not provided and reject negative totals/prices
        if not amount and services:
            amount = sum([max(0.0, float(s.get('price') or 0)) for s in services])

        if amount is not None and float(amount) < 0:
            return Response({"Success": False, "Message": "Booking amount cannot be negative."}, status=status.HTTP_400_BAD_REQUEST)
            
        gross_amount = data.get('gross_amount', amount)
        if gross_amount is not None and float(gross_amount) < 0:
            return Response({"Success": False, "Message": "Gross amount cannot be negative."}, status=status.HTTP_400_BAD_REQUEST)

        from users.models import User
        from patients.models import Patient
        from locations.models import Location
        from slots.models import SlotMaster
        from services.models import Service

        user = User.objects.get(id=user_id) if user_id else None
        patient = Patient.objects.get(patient_id=patient_id) if patient_id else None

        # Cross-patient IDOR protection: Non-admins may only book for their own linked patients
        if patient and u_type not in ['admin', 'superadmin', 'technician admin', 'technician_admin']:
            if patient.user_id != logged_in_user_id:
                return Response({"Success": False, "Message": "Access denied. You cannot create bookings for another user's patient."}, status=status.HTTP_403_FORBIDDEN)

        location = Location.objects.get(location_id=location_id) if location_id else None
        slot = SlotMaster.objects.get(slot_id=slot_id) if slot_id else None

        raw_phone = strip_tags(str(data.get('phone_number') or '')).strip() if data.get('phone_number') is not None else None
        raw_alt_phone = strip_tags(str(data.get('alternate_mobile_number') or '')).strip() if data.get('alternate_mobile_number') is not None else None

        resolved_items = []
        for svc_data in services:
            service_id = svc_data.get('service_id')
            service_obj = Service.objects.get(service_id=service_id) if service_id else None
            if service_obj:
                item_price = _resolve_service_price(
                    service_obj.service_id,
                    location_id=location_id,
                    group_id=service_obj.service_group_id,
                )
                resolved_items.append((service_obj, item_price))

        if resolved_items:
            authoritative_gross = sum(p for _, p in resolved_items)
            gross_amount = authoritative_gross
            if amount is None or float(amount) > authoritative_gross:
                amount = authoritative_gross

        booking = SlotBookingMaster.objects.create(
            user=user,
            patient=patient,
            location=location,
            slot=slot,
            address=address,
            phone_number=raw_phone,
            alternate_mobile_number=raw_alt_phone,
            gross_amount=gross_amount,
            net_amount=amount,
            status='Pending',
            payment_status=payment_status,
            payment_method=payment_method,
            consent_given=consent_given
        )
        sync_booking_instance(booking)
        
        if date:
            # Simple parse or assign date directly if model takes string, but better to set datetime
            # We'll just assign it to slot_booking_datetime for now
            booking.slot_booking_datetime = date
            booking.save()

        for service_obj, item_price in resolved_items:
            SlotBookingDetails.objects.create(
                slot_booking=booking,
                service=service_obj,
                price=item_price,
            )

        return Response({"Success": True, "Message": "Booking saved successfully", "BookingID": booking.slot_booking_id}, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({"Success": False, "Message": str(e)}, status=status.HTTP_200_OK)

@api_view(['GET'])
@permission_classes([AllowAny])
def get_patient_bookings(request):
    user_id_param = request.query_params.get('user_id')
    if not user_id_param:
        return Response({"Success": False, "Message": "user_id is required"}, status=status.HTTP_400_BAD_REQUEST)
    
    # SECURITY FIX: Cross-Patient Data Authorization
    user_info = getattr(request, 'user_info', {})
    token_user_type = str(user_info.get('UserType', '')).strip().lower()
    token_user_id = user_info.get('UserID')

    if not token_user_id:
        return Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    # If the user is not an Admin/SuperAdmin, strictly force them to only query their own ID
    if token_user_type not in ('admin', 'superadmin'):
        if str(token_user_id) != str(user_id_param):
            return Response({"Success": False, "Message": "Unauthorized access to another patient's data blocked."}, status=status.HTTP_403_FORBIDDEN)
        user_id = token_user_id
    else:
        user_id = user_id_param

    from django.db.models import Q
    from users.models import User
    from users.serializers import build_service_provider_card_dict

    target_user = User.objects.select_related('user_type').filter(id=user_id).first()
    if target_user:
        sync_patient_records_for_user(target_user)

    # Return all bookings for this patient (including newly created/pending ones prior to technician assignment)
    bookings = (
        SlotBookingMaster.objects
        .select_related('patient', 'user', 'slot', 'location', 'service_provider', 'service_provider__service_provider_profile')
        .filter(Q(user_id=user_id) | Q(patient__user_id=user_id))
        .order_by('-created_date')
    )
    data = []
    for b in bookings:
        details = SlotBookingDetails.objects.select_related('service', 'service__service_group').filter(slot_booking=b)
        services = [d.service.service_name for d in details if d.service and d.service.service_name]
        services_str = ", ".join(services) if services else "N/A"
        service_details = [
            {
                "group": d.service.service_group.service_group_name if d.service and d.service.service_group else "N/A",
                "name": d.service.service_name if d.service else "N/A",
                "price": str(d.price) if d.price is not None else "0",
            }
            for d in details
        ]
        
        # Check if reports exist and get files
        report_files = SlotBookingFile.objects.filter(slot_booking_detail__in=details, file_type='Report')
        reports = [{"filename": r.file_name, "service": r.slot_booking_detail.service.service_name if r.slot_booking_detail.service else "Unknown"} for r in report_files]
        report_exists = len(reports) > 0

        phone_no = (
            (b.patient.alternate_mobile_number if b.patient and b.patient.alternate_mobile_number else None)
            or b.phone_number
            or b.alternate_mobile_number
            or (b.user.mobile_number if b.user and b.user.mobile_number else None)
            or "N/A"
        )

        data.append({
            "BookingID": b.slot_booking_id,
            "patientName": b.patient.patient_name if b.patient and b.patient.patient_name else (b.patient_name or "N/A"),
            "phoneNumber": phone_no,
            "age": b.patient.age if b.patient and b.patient.age is not None else (b.age if b.age is not None else "N/A"),
            "gender": b.patient.gender if b.patient and b.patient.gender else (b.gender or "N/A"),
            "visitType": "Home",
            "services": services_str,
            "serviceDetails": service_details,
            "Date": localtime(b.slot_booking_datetime).strftime('%Y-%m-%d') if b.slot_booking_datetime else (localtime(b.created_date).strftime('%Y-%m-%d') if b.created_date else "N/A"),
            "slot": b.slot.slot_name if b.slot and b.slot.slot_name else "N/A",
            "location": b.location.location_name if b.location and b.location.location_name else "N/A",
            "technician_id": b.service_provider_id,
            "technician": b.service_provider.full_name if b.service_provider and b.service_provider.full_name else (b.service_provider.user_name if b.service_provider else "Pending Assignment"),
            "service_provider_card": build_service_provider_card_dict(b.service_provider, request=request),
            "Amount": str(b.net_amount) if b.net_amount else "0",
            "paymentStatus": b.payment_status or "N/A",
            "Status": b.status,
            "hasReport": report_exists,
            "reports": reports
        })
    return Response({"Success": True, "Bookings": data}, status=status.HTTP_200_OK)

@api_view(['GET'])
def get_last_booking(request):
    patient_id = request.query_params.get('patient_id')
    if not patient_id:
        return Response({"Success": False, "Message": "patient_id is required"}, status=status.HTTP_400_BAD_REQUEST)

    user_info = getattr(request, 'user_info', {})
    token_user_type = str(user_info.get('UserType', '')).strip().lower()
    token_user_id = user_info.get('UserID')

    if not token_user_id:
        return Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    last_booking = SlotBookingMaster.objects.filter(patient_id=patient_id).order_by('-created_date').first()
    if not last_booking:
        return Response({"Success": False, "Message": "No booking found"}, status=status.HTTP_404_NOT_FOUND)

    admin_roles = ['admin', 'superadmin', 'technician admin', 'technician_admin', 'doctor']
    if token_user_type in admin_roles:
        pass
    elif token_user_type in ['patient', 'partner']:
        if last_booking.user_id != token_user_id and (not last_booking.patient or last_booking.patient.user_id != token_user_id):
            return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
    elif token_user_type == 'technician':
        if last_booking.service_provider_id != token_user_id:
            return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
    else:
        return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        
    services = []
    details = SlotBookingDetails.objects.filter(slot_booking=last_booking)
    for detail in details:
        services.append({
            "service_id": detail.service.service_id if detail.service else None,
            "service_group_id": detail.service.service_group.service_group_id if detail.service and detail.service.service_group else None,
            "price": str(detail.price) if detail.price else "0",
            "service_name": detail.service.service_name if detail.service else None,
            "service_group_name": detail.service.service_group.service_group_name if detail.service and detail.service.service_group else None
        })
        
    data = {
        "slot_booking_id": last_booking.slot_booking_id,
        "location_id": last_booking.location.location_id if last_booking.location else None,
        "slot_id": last_booking.slot.slot_id if last_booking.slot else None,
        "date": localtime(last_booking.slot_booking_datetime).strftime('%Y-%m-%d') if last_booking.slot_booking_datetime else None,
        "payment_method": last_booking.payment_method,
        "address": last_booking.address,
        "prescription_file": last_booking.prescription_filename,
        "image_file": last_booking.upload_or_click_photo,
        "services": services
    }
    
    return Response({"Success": True, "Booking": data}, status=status.HTTP_200_OK)

# @api_view(['GET'])
# @permission_classes([AllowAny])
# def get_all_bookings(request):
#     date = request.query_params.get('date')
#     status_filter = request.query_params.get('status')
    
#     query = SlotBookingMaster.objects.all().order_by('-created_date')

#     # Partner filtering logic
#     user_info = getattr(request, 'user_info', {})
#     user_type = user_info.get('UserType', '').lower()
#     logged_in_user_id = user_info.get('UserID')

#     if user_type == 'partner' and logged_in_user_id:
#         query = query.filter(user_id=logged_in_user_id)
        
#     if date:
#         query = query.filter(created_date__date=date)
#     if status_filter and status_filter != 'All':
#         query = query.filter(status=status_filter)
        
#     data = []
#     for b in query:
#         data.append({
#             "id": b.slot_booking_id,
#             "patientId": b.patient.patient_id if b.patient else "N/A",
#             "phoneNo": b.patient.alternate_mobile_number if b.patient and b.patient.alternate_mobile_number else (b.user.mobile_number if b.user and b.user.mobile_number else (b.phone_number or "N/A")),
#             "patientName": b.patient.patient_name if b.patient and b.patient.patient_name else (b.patient_name or "N/A"),
#             "refNo": f"REF-{b.slot_booking_id}",
#             "bookingDate": localtime(b.slot_booking_datetime).strftime('%Y-%m-%d') if b.slot_booking_datetime else (localtime(b.created_date).strftime('%Y-%m-%d') if b.created_date else "N/A"),
#             "slot": b.slot.slot_name if b.slot and b.slot.slot_name else "N/A",
#             "paymentMethod": b.payment_method or "N/A",
#             "paymentStatus": b.payment_status or "N/A",
#             "technician": b.service_provider.full_name if b.service_provider and b.service_provider.full_name else (b.service_provider.user_name if b.service_provider else "N/A"),
#             "remarks": "N/A",
#             "isActive": b.is_active if b.is_active is not None else True,
#             # Legacy fields for dashboard compatibility
#             "mobile": b.user.mobile_number if b.user else b.phone_number,
#             "service": b.service_group.service_group_name if b.service_group else "General",
#             "date": localtime(b.slot_booking_datetime).strftime('%Y-%m-%d') if b.slot_booking_datetime else (localtime(b.created_date).strftime('%Y-%m-%d') if b.created_date else ""),
#             "time": b.slot.slot_name if b.slot else "N/A",
#             "status": b.status,
#             "amount": float(b.net_amount) if b.net_amount else 0.0,
#             "address": b.booking_address or b.address
#         })
        
#     return Response({"Success": True, "result": data}, status=status.HTTP_200_OK)

def _apply_booking_filters(request, query, include_status=True):
    from django.db.models import Q

    from_date = (request.query_params.get('from_date') or request.query_params.get('FromDate') or '').strip()
    to_date = (request.query_params.get('to_date') or request.query_params.get('ToDate') or '').strip()
    date = (request.query_params.get('date') or '').strip()
    status_filter = (request.query_params.get('status') or '').strip()
    technician_id = (request.query_params.get('technician_id') or '').strip()
    user_type_filter = (request.query_params.get('user_type') or '').strip()
    location_id = (request.query_params.get('location_id') or '').strip()
    payment_status = (request.query_params.get('payment_status') or '').strip()
    payment_method = (request.query_params.get('payment_method') or '').strip()
    service_group_id = (request.query_params.get('service_group_id') or '').strip()
    search = (request.query_params.get('search') or '').strip()

    if from_date:
        query = query.filter(slot_booking_datetime__date__gte=from_date)
    if to_date:
        query = query.filter(slot_booking_datetime__date__lte=to_date)
    if not from_date and not to_date and date:
        query = query.filter(slot_booking_datetime__date=date)

    if include_status and status_filter and status_filter.lower() != 'all':
        query = query.filter(status__iexact=status_filter)

    if technician_id and technician_id.lower() != 'all':
        tech_lower = technician_id.lower()
        if tech_lower == 'unassigned':
            query = query.filter(service_provider__isnull=True)
        elif tech_lower == 'assigned':
            query = query.filter(service_provider__isnull=False)
        else:
            try:
                query = query.filter(service_provider_id=int(technician_id))
            except ValueError:
                pass

    if user_type_filter and user_type_filter.lower() != 'all':
        query = query.filter(user__user_type__user_type_name__iexact=user_type_filter)

    if location_id and location_id.lower() != 'all':
        try:
            query = query.filter(location_id=int(location_id))
        except ValueError:
            pass

    if payment_status and payment_status.lower() != 'all':
        query = query.filter(payment_status__iexact=payment_status)

    if payment_method and payment_method.lower() != 'all':
        query = query.filter(payment_method__iexact=payment_method)

    if service_group_id and service_group_id.lower() != 'all':
        try:
            sg_int = int(service_group_id)
            query = query.filter(
                Q(service_group_id=sg_int) |
                Q(slotbookingdetails__service_group_id=sg_int) |
                Q(slotbookingdetails__service__service_group_id=sg_int)
            ).distinct()
        except ValueError:
            pass

    if search:
        query = query.filter(
            Q(patient__patient_name__icontains=search) |
            Q(patient__alternate_mobile_number__icontains=search) |
            Q(user__mobile_number__icontains=search) |
            Q(user__full_name__icontains=search) |
            Q(slot_booking_id__icontains=search) |
            Q(phone_number__icontains=search)
        )

    return query


@api_view(['GET'])
def get_all_bookings(request):
    user_info = getattr(request, 'user_info', {})
    user_type = str(user_info.get('UserType', '')).strip().lower()
    logged_in_user_id = user_info.get('UserID')
    if not logged_in_user_id:
        return Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    query = (
        SlotBookingMaster.objects
        .select_related(
            'patient',
            'user',
            'user__user_type',
            'slot',
            'service_provider',
            'service_group',
            'location',
        )
        .all()
        .order_by('-created_date')
    )

    # Role-based scoping: non-admins can only see their own records

    if user_type == 'patient':
        if logged_in_user_id:
            from django.db.models import Q
            query = query.filter(Q(user_id=logged_in_user_id) | Q(patient__user_id=logged_in_user_id))
        else:
            query = query.none()
    elif user_type == 'partner':
        if logged_in_user_id:
            query = query.filter(user_id=logged_in_user_id)
        else:
            query = query.none()
    elif user_type == 'technician':
        if logged_in_user_id:
            query = query.filter(service_provider_id=logged_in_user_id)
        else:
            query = query.none()
    elif user_type in ['admin', 'superadmin', 'doctor', 'technician admin', 'technician_admin']:
        pass
    else:
        if logged_in_user_id:
            query = query.filter(user_id=logged_in_user_id)
        else:
            query = query.none()

    query = _apply_booking_filters(request, query, include_status=True)

    from webportal_core.pagination import StandardResultsSetPagination
    paginator = StandardResultsSetPagination()
    paginated_query = paginator.paginate_queryset(query, request)

    data = []

    for b in paginated_query:
        # Patient
        patient_id = b.patient.patient_id if b.patient else "N/A"

        # Phone
        if b.patient and b.patient.alternate_mobile_number:
            phone_no = b.patient.alternate_mobile_number
        elif b.user and b.user.mobile_number:
            phone_no = b.user.mobile_number
        else:
            phone_no = b.phone_number or "N/A"

        # Patient name
        if b.patient and b.patient.patient_name:
            patient_name = b.patient.patient_name
        else:
            patient_name = b.patient_name or "N/A"

        # Technician
        if b.service_provider:
            technician = (
                b.service_provider.full_name
                if b.service_provider.full_name
                else b.service_provider.user_name
            )
        else:
            technician = "N/A"

        # Booking date
        if b.slot_booking_datetime:
            booking_date = localtime(b.slot_booking_datetime).strftime('%Y-%m-%d')
        elif b.created_date:
            booking_date = localtime(b.created_date).strftime('%Y-%m-%d')
        else:
            booking_date = "N/A"

        # Slot
        slot_name = (
            b.slot.slot_name
            if b.slot and b.slot.slot_name
            else "N/A"
        )

        # Service group
        service_name = (
            b.service_group.service_group_name
            if b.service_group
            else "General"
        )

        user_type_name = "Patient"
        user_full_name = "N/A"
        if b.user:
            if b.user.user_type:
                user_type_name = b.user.user_type.user_type_name
            user_full_name = b.user.full_name or b.user.user_name

        data.append({
            "id": b.slot_booking_id,
            "name": user_full_name,
            "userType": user_type_name,
            "patientId": patient_id,
            "phoneNo": phone_no,
            "patientName": patient_name,
            "refNo": f"REF-{b.slot_booking_id}",
            "bookingDate": booking_date,
            "slot": slot_name,
            "paymentMethod": b.payment_method or "N/A",
            "paymentStatus": b.payment_status or "N/A",
            "technician": technician,
            "remarks": "N/A",
            "isActive": (b.is_active if b.is_active is not None else True),
            "mobile": (b.user.mobile_number if b.user else b.phone_number),
            "service": service_name,
            "date": booking_date,
            "time": slot_name,
            "status": b.status,
            "amount": (float(b.net_amount) if b.net_amount else 0.0),
            "address": b.booking_address or b.address,
            "locationId": b.location_id,
            "locationName": b.location.location_name if b.location else "N/A",
            "grossAmount": float(b.gross_amount) if b.gross_amount else 0.0,
            "invoiceDiscount": float(b.invoice_discount) if b.invoice_discount else 0.0,
            "itemDiscount": float(b.item_discount) if b.item_discount else 0.0,
            "netAmount": float(b.net_amount) if b.net_amount else 0.0,
        })

    return paginator.get_paginated_response(data)

@api_view(['GET'])
def get_booking_details(request, id):
    try:
        from users.serializers import build_service_provider_card_dict
        b = SlotBookingMaster.objects.select_related(
            'service_provider', 'service_provider__service_provider_profile', 'location', 'slot', 'patient', 'user'
        ).get(slot_booking_id=id)

        user_info = getattr(request, 'user_info', {})
        token_user_type = str(user_info.get('UserType', '')).strip().lower()
        token_user_id = user_info.get('UserID')

        if not token_user_id:
            return Response({"Success": False, "Message": "Authentication required to view booking details."}, status=status.HTTP_401_UNAUTHORIZED)

        admin_roles = ['admin', 'superadmin', 'technician admin', 'technician_admin', 'consultant admin', 'consultant_admin', 'consultant']
        if token_user_type in admin_roles:
            pass
        elif token_user_type in ['patient', 'partner']:
            if b.user_id != token_user_id and (not b.patient or b.patient.user_id != token_user_id):
                return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        elif token_user_type == 'technician':
            if b.service_provider_id != token_user_id:
                return Response({"Success": False, "Message": "Access denied to unassigned booking."}, status=status.HTTP_403_FORBIDDEN)
        else:
            return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        
        services = []
        details = SlotBookingDetails.objects.filter(slot_booking=b)
        for detail in details:
            # Fetch related files
            related_files = SlotBookingFile.objects.filter(slot_booking_detail=detail)
            service_files = [f.file_name for f in related_files if f.file_type == 'Service']
            report_files = [f.file_name for f in related_files if f.file_type == 'Report']
            
            # Legacy fallback if no multiple files but legacy fields exist
            if not service_files and hasattr(detail, 'service_filename') and detail.service_filename:
                service_files.append(detail.service_filename)
            if not report_files and hasattr(detail, 'report_filename') and detail.report_filename:
                report_files.append(detail.report_filename)

            services.append({
                "id": detail.slot_booking_det_id,
                "service_id": detail.service.service_id if detail.service else None,
                "service": detail.service.service_group.service_group_name if detail.service and detail.service.service_group else "N/A",
                "bodyPart": detail.service.service_name if detail.service else "N/A",
                "price": str(detail.price) if detail.price else "0",
                "netPayable": str(detail.price) if detail.price else "0",
                "serviceFiles": service_files,
                "reportFiles": report_files
            })
            
        data = {
            "id": b.slot_booking_id,
            "location_name": b.location.location_name if b.location else "N/A",
            "slot_name": b.slot.slot_name if b.slot else "N/A",
            "visit_type": "Home",
            "visit_date": localtime(b.slot_booking_datetime).strftime('%Y-%m-%d') if b.slot_booking_datetime else (localtime(b.created_date).strftime('%Y-%m-%d') if b.created_date else "N/A"),
            "payment_mode": b.payment_method or "N/A",
            "technician_id": b.service_provider.id if b.service_provider else "",
            "service_provider_card": build_service_provider_card_dict(b.service_provider, request=request),
            "created_on": localtime(b.created_date).strftime('%d-%m-%Y %H:%M:%S') if b.created_date else "N/A",
            "patient": {
                "phoneNo": b.patient.alternate_mobile_number if b.patient and b.patient.alternate_mobile_number else (b.user.mobile_number if b.user and b.user.mobile_number else (b.phone_number or "N/A")),
                "patientName": b.patient.patient_name if b.patient and b.patient.patient_name else (b.patient_name or "N/A"),
                "weight": b.patient.weight if b.patient and b.patient.weight is not None else "0",
                "address": b.booking_address or b.address or (b.patient.address if b.patient else "N/A"),
                "email": b.patient.email if b.patient and b.patient.email else (b.user.email if b.user else "N/A"),
                "age": b.patient.age if b.patient and b.patient.age is not None else "N/A",
                "gender": b.patient.gender if b.patient and b.patient.gender else "N/A",
                "pin": b.patient.pin if b.patient and b.patient.pin else "N/A",
                "alternateNo": b.patient.alternate_mobile_number if b.patient and b.patient.alternate_mobile_number else "N/A"
            },
            "prescriptionFile": b.prescription_filename if hasattr(b, 'prescription_filename') else None,
            "imageFile": b.upload_or_click_photo if hasattr(b, 'upload_or_click_photo') else None,
            "services": services,
            "amount": float(b.net_amount) if b.net_amount else 0.0,
            "gross_amount": float(b.gross_amount) if b.gross_amount else 0.0,
            "net_amount": float(b.net_amount) if b.net_amount else 0.0,
            "item_discount": float(b.item_discount) if b.item_discount else 0.0,
            "invoice_discount": float(b.invoice_discount) if b.invoice_discount else 0.0
        }
        return Response({"Success": True, "Booking": data}, status=status.HTTP_200_OK)
    except SlotBookingMaster.DoesNotExist:
        return Response({"Success": False, "Message": "Booking not found"}, status=status.HTTP_404_NOT_FOUND)

import os
from django.conf import settings
from django.utils.timezone import localtime
from django.core.files.storage import FileSystemStorage

@api_view(['POST'])
def upload_booking_file(request, id):
    try:
        detail = SlotBookingDetails.objects.get(slot_booking_det_id=id)
        booking = detail.slot_booking
        user_info = getattr(request, 'user_info', {})
        token_user_type = str(user_info.get('UserType', '')).strip().lower()
        token_user_id = user_info.get('UserID')

        if not token_user_id:
            return Response({"Success": False, "Message": "Authentication required to upload files."}, status=status.HTTP_401_UNAUTHORIZED)

        admin_roles = ['admin', 'superadmin', 'technician admin', 'technician_admin']
        if token_user_type in admin_roles:
            pass
        elif token_user_type == 'technician':
            if booking.service_provider_id != token_user_id:
                return Response({"Success": False, "Message": "Access denied. You can only upload files for your assigned bookings."}, status=status.HTTP_403_FORBIDDEN)
        elif token_user_type in ['patient', 'partner']:
            if booking.user_id != token_user_id and (not booking.patient or booking.patient.user_id != token_user_id):
                return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        else:
            return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        file_obj = request.FILES.get('file')
        file_type = request.data.get('type') # 'Service' or 'Report'
        
        if not file_obj or not file_type:
            return Response({"Success": False, "Message": "File or type missing"}, status=status.HTTP_400_BAD_REQUEST)
            
        filename, err = secure_save_file(file_obj)
        if err:
            return Response({"Success": False, "Message": err}, status=status.HTTP_400_BAD_REQUEST)

        extension = os.path.splitext(filename)[1]
        
        SlotBookingFile.objects.create(
            slot_booking_detail=detail,
            file_type=file_type,
            file_name=filename,
            file_extension=extension
        )
        
        return Response({"Success": True, "Message": "File uploaded successfully", "filename": filename}, status=status.HTTP_200_OK)
    except SlotBookingDetails.DoesNotExist:
        return Response({"Success": False, "Message": "Service detail not found"}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({"Success": False, "Message": "Upload failed."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

from .payment_views import (
    create_order,
    verify_payment,
    get_booking_payment_status,
    create_recharge,
    verify_recharge,
    pay_booking_with_wallet,
    get_wallet_balance,
    razorpay_webhook,
)


@api_view(['GET'])
def get_dashboard_stats(request):
    try:
        user_info = getattr(request, 'user_info', {})
        user_type = str(user_info.get('UserType', '')).strip().lower()
        logged_in_user_id = user_info.get('UserID')

        if not logged_in_user_id:
            return Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

        if user_type not in ['admin', 'superadmin', 'technician admin', 'technician_admin', 'partner']:
            return Response({"Success": False, "Message": "Access denied to dashboard statistics."}, status=status.HTTP_403_FORBIDDEN)

        query = SlotBookingMaster.objects.all()

        if user_type == 'partner':
            query = query.filter(user_id=logged_in_user_id)

        query = _apply_booking_filters(request, query, include_status=False)
            
        pending_bookings = query.filter(status='Pending').count()
        confirmed_bookings = query.filter(status='Booked').count()
        in_progress_bookings = query.filter(status='In Progress').count()
        completed_bookings = query.filter(status='Completed').count()
        cancelled_bookings = query.filter(status__iexact='Cancelled').count()
        
        result = {
            "PendingBookings": pending_bookings,
            "ConfirmedBookings": confirmed_bookings,
            "BookingInProgress": in_progress_bookings,
            "BookingPerformed": completed_bookings,
            "CancelledBookings": cancelled_bookings,
            "ReportFilesUploaded": 0,
            "ServiceFilesUploaded": 0
        }
        return Response({"Success": True, "result": result}, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({"Success": False, "Message": str(e)}, status=status.HTTP_200_OK)
@api_view(['POST'])
def upload_prescription_file(request, id):
    try:
        booking = SlotBookingMaster.objects.get(slot_booking_id=id)
        user_info = getattr(request, 'user_info', {})
        token_user_type = str(user_info.get('UserType', '')).strip().lower()
        token_user_id = user_info.get('UserID')

        if not token_user_id:
            return Response({"Success": False, "Message": "Authentication required to upload prescriptions."}, status=status.HTTP_401_UNAUTHORIZED)

        admin_roles = ['admin', 'superadmin', 'technician admin', 'technician_admin']
        if token_user_type in admin_roles:
            pass
        elif token_user_type in ['patient', 'partner']:
            if booking.user_id != token_user_id and (not booking.patient or booking.patient.user_id != token_user_id):
                return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        elif token_user_type == 'technician':
            if booking.service_provider_id != token_user_id:
                return Response({"Success": False, "Message": "Access denied to unassigned booking."}, status=status.HTTP_403_FORBIDDEN)
        else:
            return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        file_obj = request.FILES.get('file')
        if not file_obj:
            return Response({'Success': False, 'Message': 'File missing'}, status=status.HTTP_400_BAD_REQUEST)

        filename, err = secure_save_file(file_obj, subfolder='prescriptions')
        if err:
            return Response({'Success': False, 'Message': err}, status=status.HTTP_400_BAD_REQUEST)
        
        if booking.prescription_filename:
            new_val = booking.prescription_filename + "," + filename
            if len(new_val) <= 255:
                booking.prescription_filename = new_val
        else:
            booking.prescription_filename = filename
            
        booking.save()
        return Response({'Success': True, 'Message': 'Prescription uploaded successfully', 'filename': filename}, status=status.HTTP_200_OK)
    except SlotBookingMaster.DoesNotExist:
        return Response({'Success': False, 'Message': 'Booking not found'}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({'Success': False, 'Message': 'Upload failed.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@api_view(['POST'])
def upload_image_file(request, id):
    try:
        booking = SlotBookingMaster.objects.get(slot_booking_id=id)
        user_info = getattr(request, 'user_info', {})
        token_user_type = str(user_info.get('UserType', '')).strip().lower()
        token_user_id = user_info.get('UserID')

        if not token_user_id:
            return Response({"Success": False, "Message": "Authentication required to upload photos."}, status=status.HTTP_401_UNAUTHORIZED)

        admin_roles = ['admin', 'superadmin', 'technician admin', 'technician_admin']
        if token_user_type in admin_roles:
            pass
        elif token_user_type in ['patient', 'partner']:
            if booking.user_id != token_user_id and (not booking.patient or booking.patient.user_id != token_user_id):
                return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        elif token_user_type == 'technician':
            if booking.service_provider_id != token_user_id:
                return Response({"Success": False, "Message": "Access denied to unassigned booking."}, status=status.HTTP_403_FORBIDDEN)
        else:
            return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        file_obj = request.FILES.get('file')
        if not file_obj:
            return Response({'Success': False, 'Message': 'File missing'}, status=status.HTTP_400_BAD_REQUEST)
        
        filename, err = secure_save_file(file_obj, subfolder='images')
        if err:
            return Response({'Success': False, 'Message': err}, status=status.HTTP_400_BAD_REQUEST)

        booking.upload_or_click_photo = filename
        booking.save()
        return Response({'Success': True, 'Message': 'Image uploaded successfully', 'filename': filename}, status=status.HTTP_200_OK)
    except SlotBookingMaster.DoesNotExist:
        return Response({'Success': False, 'Message': 'Booking not found'}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({'Success': False, 'Message': 'Upload failed.'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@api_view(['POST', 'PATCH'])
def update_booking_status(request, id):
    try:
        booking = SlotBookingMaster.objects.get(slot_booking_id=id)
        user_info = getattr(request, 'user_info', {})
        token_user_type = str(user_info.get('UserType', '')).strip().lower()
        token_user_id = user_info.get('UserID')

        if not token_user_id:
            return Response({"Success": False, "Message": "Authentication required to update booking status."}, status=status.HTTP_401_UNAUTHORIZED)

        admin_roles = ['admin', 'superadmin', 'technician admin', 'technician_admin']
        if token_user_type in admin_roles:
            pass
        elif token_user_type == 'technician' and booking.service_provider_id == token_user_id:
            pass
        else:
            return Response({'Success': False, 'Message': 'Access denied. You cannot modify the status of this booking.'}, status=status.HTTP_403_FORBIDDEN)

        new_status = request.data.get('status', 'Completed')
        booking.status = new_status
        booking.save()
        return Response({'Success': True, 'Message': f'Status updated to {new_status}'}, status=status.HTTP_200_OK)
    except SlotBookingMaster.DoesNotExist:
        return Response({'Success': False, 'Message': 'Booking not found'}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({'Success': False, 'Message': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@api_view(['POST', 'PATCH'])
def update_payment_status(request, id):
    try:
        booking = SlotBookingMaster.objects.get(slot_booking_id=id)
        user_info = getattr(request, 'user_info', {})
        token_user_type = str(user_info.get('UserType', '')).strip().lower()
        token_user_id = user_info.get('UserID')

        if not token_user_id:
            return Response({'Success': False, 'Message': 'Authentication required to update payment status.'}, status=status.HTTP_401_UNAUTHORIZED)

        raw_payment_status = request.data.get('payment_status')
        payment_status_val = str(raw_payment_status).strip() if raw_payment_status else 'Paid'

        if token_user_type in ['admin', 'superadmin']:
            pass
        elif token_user_type == 'technician':
            if booking.service_provider_id != int(token_user_id):
                return Response({'Success': False, 'Message': 'Access denied. This booking is not assigned to you.'}, status=status.HTTP_403_FORBIDDEN)
            if payment_status_val.lower() not in ['paid', 'collected', 'completed']:
                return Response({'Success': False, 'Message': 'Technicians can only mark payment as Paid / Collected.'}, status=status.HTTP_403_FORBIDDEN)
            payment_status_val = 'Paid'
        else:
            return Response({'Success': False, 'Message': 'Unauthorized. Administrator or assigned technician access required to modify payment status.'}, status=status.HTTP_403_FORBIDDEN)

        booking.payment_status = payment_status_val
        booking.save(update_fields=['payment_status'])
        return Response({'Success': True, 'Message': f'Payment status updated to {payment_status_val}', 'paymentStatus': payment_status_val}, status=status.HTTP_200_OK)
    except SlotBookingMaster.DoesNotExist:
        return Response({'Success': False, 'Message': 'Booking not found'}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({'Success': False, 'Message': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@api_view(['GET'])
def get_technician_bookings(request):
    user_info = getattr(request, 'user_info', {})
    token_user_type = str(user_info.get('UserType', '')).strip().lower()
    token_user_id = user_info.get('UserID')

    if not token_user_id:
        return Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    admin_roles = ['admin', 'superadmin', 'technician admin', 'technician_admin']
    if token_user_type in admin_roles:
        technician_id = request.query_params.get('technician_id') or token_user_id
    elif token_user_type == 'technician':
        # Enforce that a technician can ONLY see their own bookings (prevents cross-technician data leaks)
        technician_id = token_user_id
    else:
        return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

    if not technician_id:
        return Response({"Success": False, "Message": "technician_id is required"}, status=status.HTTP_400_BAD_REQUEST)
    
    query = SlotBookingMaster.objects.filter(service_provider_id=technician_id).order_by('-created_date')
    
    search = request.query_params.get('search')
    if search:
        from django.db.models import Q
        query = query.filter(
            Q(patient__patient_name__icontains=search) |
            Q(patient__alternate_mobile_number__icontains=search) |
            Q(user__mobile_number__icontains=search) |
            Q(slot_booking_id__icontains=search) |
            Q(phone_number__icontains=search)
        )
    
    pending_bookings = query.exclude(status='Completed').count()
    completed_bookings = query.filter(status='Completed').count()
    
    from webportal_core.pagination import StandardResultsSetPagination
    paginator = StandardResultsSetPagination()
    paginated_query = paginator.paginate_queryset(query, request)
    
    data = []
    for b in paginated_query:
        details = SlotBookingDetails.objects.filter(slot_booking=b)
        files_count = 0
        for d in details:
            if d.service_filename:
                files_count += 1
            if d.report_filename:
                files_count += 1
            files_count += SlotBookingFile.objects.filter(slot_booking_detail=d).count()
                
        data.append({
            "id": b.slot_booking_id,
            "patientId": b.patient.patient_id if b.patient else "N/A",
            "phoneNo": b.patient.alternate_mobile_number if b.patient and b.patient.alternate_mobile_number else (b.user.mobile_number if b.user and b.user.mobile_number else (b.phone_number or "N/A")),
            "patientName": b.patient.patient_name if b.patient and b.patient.patient_name else (b.patient_name or "N/A"),
            "refNo": f"REF-{b.slot_booking_id}",
            "bookingDate": localtime(b.slot_booking_datetime).strftime('%Y-%m-%d') if b.slot_booking_datetime else (localtime(b.created_date).strftime('%Y-%m-%d') if b.created_date else "N/A"),
            "slot": b.slot.slot_name if b.slot and b.slot.slot_name else "N/A",
            "paymentMethod": b.payment_method or "N/A",
            "paymentStatus": b.payment_status or "N/A",
            "technician": b.service_provider.full_name if b.service_provider and b.service_provider.full_name else (b.service_provider.user_name if b.service_provider else "N/A"),
            "remarks": "Assigned",
            "status": b.status or "Pending",
            "amount": float(b.net_amount if b.net_amount is not None else (b.gross_amount or 0.0)),
            "files": files_count,
            "isActive": b.is_active if b.is_active is not None else True,
        })
        
    result = {
        "PendingCases": pending_bookings,
        "CompletedCases": completed_bookings,
        "Bookings": data
    }
    
    return Response({
        "Success": True, 
        "count": paginator.page.paginator.count,
        "next": paginator.get_next_link(),
        "previous": paginator.get_previous_link(),
        "total_pages": paginator.page.paginator.num_pages,
        "current_page": paginator.page.number,
        "result": result
    }, status=status.HTTP_200_OK)

@api_view(['POST', 'PATCH'])
def update_booking(request):
    try:
        from services.models import Service
        from locations.models import Location
        from slots.models import SlotMaster
        from django.utils.html import strip_tags

        user_info = getattr(request, 'user_info', {})
        token_user_type = str(user_info.get('UserType', '')).strip().lower()
        token_user_id = user_info.get('UserID')

        if not token_user_id:
            return Response({"Success": False, "Message": "Authentication required to update booking."}, status=status.HTTP_401_UNAUTHORIZED)

        data = request.data
        booking_id = data.get('booking_id')
        if not booking_id:
            return Response({"Success": False, "Message": "booking_id is required"}, status=status.HTTP_400_BAD_REQUEST)

        booking = SlotBookingMaster.objects.get(slot_booking_id=booking_id)

        # Object-level BOLA / IDOR check
        admin_roles = ['admin', 'superadmin', 'technician admin', 'technician_admin']
        if token_user_type in admin_roles:
            pass
        elif token_user_type == 'technician':
            if booking.service_provider_id != token_user_id:
                return Response({"Success": False, "Message": "Access denied to unassigned booking."}, status=status.HTTP_403_FORBIDDEN)
        elif token_user_type in ['patient', 'partner']:
            if booking.user_id != token_user_id and (not booking.patient or booking.patient.user_id != token_user_id):
                return Response({"Success": False, "Message": "Access denied. You do not own this booking."}, status=status.HTTP_403_FORBIDDEN)
        else:
            return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        
        payment_method = data.get('payment_method', booking.payment_method)
        services = data.get('services')
        
        resolved_items = None
        if services is not None:
            resolved_items = []
            loc_id_for_price = data.get('location_id') or booking.location_id
            for svc_data in services:
                service_id = svc_data.get('service_id')
                service_obj = Service.objects.get(service_id=service_id) if service_id else None
                if service_obj:
                    item_price = _resolve_service_price(
                        service_obj.service_id,
                        location_id=loc_id_for_price,
                        group_id=service_obj.service_group_id,
                    )
                    resolved_items.append((service_obj, item_price))

        amount = data.get('amount')
        if resolved_items is not None:
            authoritative_gross = sum(p for _, p in resolved_items)
            gross_amount = authoritative_gross
            if amount is None or float(amount) > authoritative_gross or float(amount) == 0 and authoritative_gross > 0:
                net_amount = authoritative_gross
            else:
                net_amount = float(amount)
        else:
            gross_amount = booking.gross_amount
            net_amount = float(amount) if amount is not None else booking.net_amount

        if net_amount is not None and float(net_amount) < 0:
            return Response({"Success": False, "Message": "Amount cannot be negative."}, status=status.HTTP_400_BAD_REQUEST)

        booking.payment_method = payment_method
        booking.gross_amount = gross_amount
        booking.net_amount = net_amount
        
        # Additional fields from form
        if 'location_id' in data and data['location_id']:
            booking.location = Location.objects.get(location_id=data['location_id'])
        if 'slot_id' in data and data['slot_id']:
            booking.slot = SlotMaster.objects.get(slot_id=data['slot_id'])
        if 'date' in data and data['date']:
            from datetime import datetime
            dt = datetime.strptime(data['date'], '%Y-%m-%d')
            booking.slot_booking_datetime = dt
        if 'address' in data:
            booking.address = strip_tags(str(data['address'] or '')).strip()

        # Strictly restrict payment_status updates to Administrators only (prevents Payment Forgery)
        if 'payment_status' in data and token_user_type in ['admin', 'superadmin']:
            booking.payment_status = data['payment_status']

        # Prevent path traversal / arbitrary file injection in prescription_file & image_file
        if 'prescription_file' in data and data['prescription_file'] is not None:
            raw_pres = str(data['prescription_file']).strip()
            if '..' in raw_pres or '<' in raw_pres or '>' in raw_pres:
                return Response({"Success": False, "Message": "Invalid prescription filename."}, status=status.HTTP_400_BAD_REQUEST)
            if token_user_type in admin_roles or raw_pres == '' or raw_pres == (booking.prescription_filename or ''):
                booking.prescription_filename = raw_pres

        if 'image_file' in data and data['image_file'] is not None:
            raw_img = str(data['image_file']).strip()
            if '..' in raw_img or '<' in raw_img or '>' in raw_img:
                return Response({"Success": False, "Message": "Invalid image filename."}, status=status.HTTP_400_BAD_REQUEST)
            if token_user_type in admin_roles or raw_img == '' or raw_img == (booking.upload_or_click_photo or ''):
                booking.upload_or_click_photo = raw_img
            
        booking.save()
        sync_booking_instance(booking)

        if resolved_items is not None:
            SlotBookingDetails.objects.filter(slot_booking=booking).delete()
            for service_obj, item_price in resolved_items:
                SlotBookingDetails.objects.create(
                    slot_booking=booking,
                    service=service_obj,
                    price=item_price,
                )

        return Response({"Success": True, "Message": "Booking updated successfully", "BookingID": booking.slot_booking_id}, status=status.HTTP_200_OK)
    except SlotBookingMaster.DoesNotExist:
        return Response({"Success": False, "Message": "Booking not found"}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({"Success": False, "Message": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


ACCOUNTS_BILLING_ROLES = {'accounts', 'accounts admin', 'accounts_admin', 'accountsadmin'}


def _require_accounts_access(request):
    user_info = getattr(request, 'user_info', {})
    u_type = str(user_info.get('UserType', '')).strip().lower()
    user_id = user_info.get('UserID')
    if not user_id:
        return None, Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
    if u_type not in ACCOUNTS_BILLING_ROLES:
        return None, Response({"Success": False, "Message": "Access denied. Accounts privileges required."}, status=status.HTTP_403_FORBIDDEN)
    return user_id, None


def _get_billed_booking_map():
    """Returns mapping {booking_id: invoice_number} for all non-cancelled PartnerInvoices."""
    billed = {}
    line_items = PartnerInvoiceLineItem.objects.select_related('invoice').exclude(invoice__status='CANCELLED')
    for item in line_items:
        for bid in (item.booking_ids or []):
            try:
                billed[int(bid)] = item.invoice.invoice_number
            except (TypeError, ValueError):
                pass
    return billed


def _compute_booking_rate_breakdown(b, svc_rate_map, grp_rate_map):
    """Computes saved booking net total, Option-C partner rate total, service names, and modality allocations."""
    from decimal import Decimal
    b_net = Decimal(str(b.net_amount or 0))
    details = list(SlotBookingDetails.objects.select_related('service', 'service__service_group', 'service_group').filter(slot_booking=b))

    booking_partner_total = Decimal('0.00')
    service_names = []
    detail_allocations = []

    if details:
        sum_detail_prices = sum(Decimal(str(d.price or 0)) for d in details)
        for idx, d in enumerate(details):
            sg = (d.service.service_group if d.service and d.service.service_group else None) or d.service_group or b.service_group
            sg_id = sg.service_group_id if sg else None
            sg_name = sg.service_group_name if sg else 'General Cases'
            svc_name = d.service.service_name if d.service else sg_name
            service_names.append(svc_name)

            if sum_detail_prices > 0:
                alloc_net = (b_net * Decimal(str(d.price or 0)) / sum_detail_prices).quantize(Decimal('0.01'))
            elif idx == 0:
                alloc_net = b_net
            else:
                alloc_net = Decimal('0.00')

            fixed = None
            if d.service_id and d.service_id in svc_rate_map:
                fixed = svc_rate_map[d.service_id]
            elif sg_id and sg_id in grp_rate_map:
                fixed = grp_rate_map[sg_id]

            partner_amt = fixed if fixed is not None else alloc_net
            booking_partner_total += partner_amt

            detail_allocations.append({
                'sg_id': sg_id,
                'sg_name': sg_name,
                'alloc_net': alloc_net,
                'partner_amt': partner_amt,
                'has_fixed_rate': fixed is not None,
            })
    else:
        sg = b.service_group
        sg_id = sg.service_group_id if sg else None
        sg_name = sg.service_group_name if sg else 'General Cases'
        service_names.append(sg_name)
        fixed = grp_rate_map.get(sg_id) if sg_id else None
        partner_amt = fixed if fixed is not None else b_net
        booking_partner_total = partner_amt
        detail_allocations.append({
            'sg_id': sg_id,
            'sg_name': sg_name,
            'alloc_net': b_net,
            'partner_amt': partner_amt,
            'has_fixed_rate': fixed is not None,
        })

    return b_net, booking_partner_total, service_names, detail_allocations


@api_view(['GET'])
def accounts_dashboard_summary(request):
    _, auth_err = _require_accounts_access(request)
    if auth_err:
        return auth_err

    from decimal import Decimal
    from datetime import datetime
    from django.db.models import Q
    from users.models import User, PartnerProfile

    active_partner_profiles = PartnerProfile.objects.filter(is_active=True)
    total_partners = active_partner_profiles.count()
    active_partner_user_ids = set(active_partner_profiles.values_list('user_id', flat=True))
    billed_map = _get_billed_booking_map()
    billed_ids = set(billed_map.keys())

    month_param = (request.query_params.get('month') or '').strip()
    filter_year, filter_month = None, None
    if month_param:
        try:
            dt_m = datetime.strptime(month_param, '%Y-%m')
            filter_year, filter_month = dt_m.year, dt_m.month
        except ValueError:
            pass

    billable_partner_bookings = SlotBookingMaster.objects.filter(
        user__user_type__user_type_name__iexact='Partner',
        user_id__in=active_partner_user_ids
    ).exclude(is_active=False).exclude(status__iexact='Cancelled')

    if filter_year and filter_month:
        billable_partner_bookings = billable_partner_bookings.filter(
            Q(slot_booking_datetime__year=filter_year, slot_booking_datetime__month=filter_month) |
            Q(slot_booking_datetime__isnull=True, created_date__year=filter_year, created_date__month=filter_month)
        )

    unbilled_count = 0
    unbilled_amount = Decimal('0.00')
    for bk in billable_partner_bookings:
        if bk.slot_booking_id not in billed_ids:
            unbilled_count += 1
            unbilled_amount += Decimal(str(bk.net_amount or 0))

    active_invoices = PartnerInvoice.objects.exclude(status='CANCELLED')
    if filter_year and filter_month:
        active_invoices = active_invoices.filter(invoice_date__year=filter_year, invoice_date__month=filter_month)
    total_invoices = active_invoices.count()
    total_billed = sum((inv.total_amount or Decimal('0.00')) for inv in active_invoices)
    total_paid = sum((inv.paid_amount or Decimal('0.00')) for inv in active_invoices)
    outstanding_amount = max(Decimal('0.00'), total_billed - total_paid)

    return Response({
        "Success": True,
        "summary": {
            "total_partners": total_partners,
            "unbilled_completed_cases": unbilled_count,
            "unbilled_estimated_amount": float(unbilled_amount),
            "total_invoices": total_invoices,
            "total_billed_amount": float(total_billed),
            "total_paid_amount": float(total_paid),
            "outstanding_amount": float(outstanding_amount),
        }
    }, status=status.HTTP_200_OK)


def _parse_accounts_date_range(from_date_str, to_date_str):
    """Parse optional YYYY-MM-DD bounds for billing queries; return (d1, d2, error_response)."""
    from datetime import datetime
    d1, d2 = None, None
    try:
        if from_date_str:
            d1 = datetime.strptime(from_date_str.strip(), '%Y-%m-%d').date()
        if to_date_str:
            d2 = datetime.strptime(to_date_str.strip(), '%Y-%m-%d').date()
    except ValueError:
        return None, None, Response({"Success": False, "Message": "Dates must be in YYYY-MM-DD format."}, status=status.HTTP_400_BAD_REQUEST)
    if d1 and d2 and d1 > d2:
        return None, None, Response({"Success": False, "Message": "from_date cannot be after to_date."}, status=status.HTTP_400_BAD_REQUEST)
    return d1, d2, None


def _apply_booking_date_filter(qs, d1, d2):
    """Scope SlotBookingMaster queryset to visit date (falling back to created_date)."""
    from django.db.models import Q
    if d1 and d2:
        return qs.filter(
            Q(slot_booking_datetime__date__gte=d1, slot_booking_datetime__date__lte=d2) |
            Q(slot_booking_datetime__isnull=True, created_date__date__gte=d1, created_date__date__lte=d2)
        )
    if d1:
        return qs.filter(
            Q(slot_booking_datetime__date__gte=d1) |
            Q(slot_booking_datetime__isnull=True, created_date__date__gte=d1)
        )
    if d2:
        return qs.filter(
            Q(slot_booking_datetime__date__lte=d2) |
            Q(slot_booking_datetime__isnull=True, created_date__date__lte=d2)
        )
    return qs


@api_view(['GET'])
def accounts_billable_partners(request):
    """
    Return only active partners that have matching cases (> 0) for the selected period/location,
    along with distinct locations having cases in that period.
    """
    _, auth_err = _require_accounts_access(request)
    if auth_err:
        return auth_err

    from decimal import Decimal
    from users.models import PartnerProfile
    from users.serializers import PartnerProfileSerializer

    from_date_str = request.query_params.get('from_date') or ''
    to_date_str = request.query_params.get('to_date') or ''
    location_id_raw = (request.query_params.get('location_id') or '').strip()
    include_billed = str(request.query_params.get('include_billed', 'false')).lower() in ('true', '1')

    d1, d2, err_resp = _parse_accounts_date_range(from_date_str, to_date_str)
    if err_resp:
        return err_resp

    loc_id = None
    if location_id_raw:
        try:
            loc_id = int(location_id_raw)
        except ValueError:
            return Response({"Success": False, "Message": "location_id must be a valid integer."}, status=status.HTTP_400_BAD_REQUEST)

    active_profiles = list(
        PartnerProfile.objects
        .select_related('user')
        .filter(is_active=True)
        .order_by('company_name', 'user__full_name', 'user__user_name')
    )
    active_user_ids = [pp.user_id for pp in active_profiles]

    bookings_qs = (
        SlotBookingMaster.objects
        .select_related('location')
        .filter(user_id__in=active_user_ids)
        .exclude(is_active=False)
        .exclude(status__iexact='Cancelled')
    )
    bookings_qs = _apply_booking_date_filter(bookings_qs, d1, d2)

    billed_ids = set(_get_billed_booking_map().keys())
    period_locations = {}
    partner_stats = {}

    for b in bookings_qs:
        if not include_billed and b.slot_booking_id in billed_ids:
            continue
        if b.location_id and b.location:
            period_locations[b.location_id] = b.location.location_name
        if loc_id is not None and b.location_id != loc_id:
            continue

        uid = b.user_id
        if uid not in partner_stats:
            partner_stats[uid] = {'count': 0, 'amount': Decimal('0.00')}
        partner_stats[uid]['count'] += 1
        partner_stats[uid]['amount'] += Decimal(str(b.net_amount or 0))

    partners_out = []
    for pp in active_profiles:
        stats = partner_stats.get(pp.user_id)
        if not stats or stats['count'] <= 0:
            continue
        serialized = PartnerProfileSerializer(pp).data
        serialized['cases_count'] = stats['count']
        serialized['estimated_amount'] = float(stats['amount'])
        partners_out.append(serialized)

    locations_out = [
        {'location_id': lid, 'location_name': lname}
        for lid, lname in sorted(period_locations.items(), key=lambda x: (x[1] or '').lower())
    ]

    return Response({
        'Success': True,
        'partners': partners_out,
        'locations': locations_out,
    }, status=status.HTTP_200_OK)


@api_view(['GET'])
def accounts_billable_cases(request):
    _, auth_err = _require_accounts_access(request)
    if auth_err:
        return auth_err

    from decimal import Decimal
    from datetime import datetime
    from django.db.models import Q
    from users.models import PartnerProfile, PartnerServiceRate
    from users.serializers import PartnerProfileSerializer

    partner_id_raw = request.query_params.get('partner_id')
    from_date_str = request.query_params.get('from_date')
    to_date_str = request.query_params.get('to_date')
    location_id_raw = (request.query_params.get('location_id') or '').strip()
    include_billed = str(request.query_params.get('include_billed', 'false')).lower() in ('true', '1')

    if not partner_id_raw:
        return Response({"Success": False, "Message": "partner_id is required."}, status=status.HTTP_400_BAD_REQUEST)

    pp = PartnerProfile.objects.select_related('user').filter(
        Q(user_id=partner_id_raw) | Q(id=partner_id_raw)
    ).first()
    if not pp:
        return Response({"Success": False, "Message": "Partner billing profile not found."}, status=status.HTTP_404_NOT_FOUND)

    d1, d2, err_resp = _parse_accounts_date_range(from_date_str, to_date_str)
    if err_resp:
        return err_resp

    qs = SlotBookingMaster.objects.select_related('patient', 'service_group', 'location').filter(
        user_id=pp.user_id
    ).exclude(is_active=False).exclude(status__iexact='Cancelled').order_by('slot_booking_datetime', 'created_date', 'slot_booking_id')

    qs = _apply_booking_date_filter(qs, d1, d2)

    if location_id_raw:
        try:
            qs = qs.filter(location_id=int(location_id_raw))
        except ValueError:
            return Response({"Success": False, "Message": "location_id must be a valid integer."}, status=status.HTTP_400_BAD_REQUEST)

    # Load active contracted PartnerServiceRates (Option C)
    rates = PartnerServiceRate.objects.filter(partner_profile=pp, is_active=True)
    svc_rate_map = {r.service_id: r.fixed_rate for r in rates if r.service_id}
    grp_rate_map = {r.service_group_id: r.fixed_rate for r in rates if not r.service_id and r.service_group_id}

    billed_map = _get_billed_booking_map()
    period_label = ''
    if from_date_str and to_date_str:
        try:
            p1 = datetime.strptime(from_date_str, '%Y-%m-%d').strftime('%d-%m-%Y')
            p2 = datetime.strptime(to_date_str, '%Y-%m-%d').strftime('%d-%m-%Y')
            period_label = f"{p1} to {p2}"
        except Exception:
            period_label = f"{from_date_str} to {to_date_str}"

    grouped = {}
    cases = []

    for b in qs:
        bid = b.slot_booking_id
        billed_inv_no = billed_map.get(bid)
        already_billed = billed_inv_no is not None
        if already_billed and not include_billed:
            continue

        b_net, booking_partner_total, service_names, detail_allocations = _compute_booking_rate_breakdown(
            b, svc_rate_map, grp_rate_map
        )

        # Add to grouped modality buckets (only unbilled cases automatically populate invoice groups)
        if not already_billed:
            seen_sg_for_booking = set()
            for item in detail_allocations:
                g_key = str(item['sg_id'] or item['sg_name'])
                if g_key not in grouped:
                    grouped[g_key] = {
                        'service_group_id': item['sg_id'],
                        'service_group_name': item['sg_name'],
                        'description': f"{item['sg_name']} Cases Reported" if 'case' not in item['sg_name'].lower() else item['sg_name'],
                        'cases_count': 0,
                        'period_label': period_label,
                        'booking_net_amount': Decimal('0.00'),
                        'partner_rate_amount': Decimal('0.00'),
                        'has_partner_rate': False,
                        'booking_ids': [],
                    }
                if bid not in seen_sg_for_booking:
                    grouped[g_key]['cases_count'] += 1
                    grouped[g_key]['booking_ids'].append(bid)
                    seen_sg_for_booking.add(g_key)
                grouped[g_key]['booking_net_amount'] += item['alloc_net']
                grouped[g_key]['partner_rate_amount'] += item['partner_amt']
                if item['has_fixed_rate']:
                    grouped[g_key]['has_partner_rate'] = True

        visit_dt = b.slot_booking_datetime or b.created_date
        cases.append({
            'booking_id': bid,
            'date': localtime(visit_dt).strftime('%Y-%m-%d') if visit_dt else '',
            'patient_name': b.patient.patient_name if b.patient and b.patient.patient_name else (b.patient_name or 'N/A'),
            'services': ", ".join(service_names) if service_names else 'N/A',
            'location': b.location.location_name if b.location else 'N/A',
            'net_amount': float(b_net),
            'partner_rate_amount': float(booking_partner_total),
            'booking_status': b.status or 'Pending',
            'payment_status': b.payment_status or 'Pending',
            'already_billed': already_billed,
            'billed_invoice_number': billed_inv_no or '',
            'service_items': [
                {
                    'service_group_id': item['sg_id'],
                    'service_group_name': item['sg_name'],
                    'alloc_net': float(item['alloc_net']),
                    'partner_amt': float(item['partner_amt']),
                    'has_fixed_rate': item['has_fixed_rate'],
                }
                for item in detail_allocations
            ],
        })

    if not period_label:
        case_dates = [c['date'] for c in cases if c.get('date')]
        if case_dates:
            s_from = min(case_dates)
            s_to = max(case_dates)
            p1 = datetime.strptime(s_from, '%Y-%m-%d').strftime('%d-%m-%Y')
            p2 = datetime.strptime(s_to, '%Y-%m-%d').strftime('%d-%m-%Y')
            period_label = f"{p1} to {p2}"
        else:
            s_from = timezone.localdate().strftime('%Y-%m-%d')
            s_to = s_from
            period_label = f"{timezone.localdate().strftime('%d-%m-%Y')} to {timezone.localdate().strftime('%d-%m-%Y')}"
    else:
        s_from = from_date_str
        s_to = to_date_str

    grouped_list = []
    for g in grouped.values():
        cnt = g['cases_count'] or 1
        grouped_list.append({
            'service_group_id': g['service_group_id'],
            'service_group_name': g['service_group_name'],
            'description': g['description'],
            'cases_count': g['cases_count'],
            'period_label': g['period_label'] or period_label,
            'booking_net_amount': float(g['booking_net_amount']),
            'partner_rate_amount': float(g['partner_rate_amount']),
            'has_partner_rate': g['has_partner_rate'],
            'unit_rate_booking': float((g['booking_net_amount'] / cnt).quantize(Decimal('0.01'))),
            'unit_rate_partner': float((g['partner_rate_amount'] / cnt).quantize(Decimal('0.01'))),
            'booking_ids': g['booking_ids'],
        })

    return Response({
        'Success': True,
        'partner_profile': PartnerProfileSerializer(pp).data,
        'suggested_invoice_number': generate_u4rad_invoice_number(pp.invoice_prefix),
        'suggested_period_from': s_from,
        'suggested_period_to': s_to,
        'period_label': period_label,
        'grouped_services': grouped_list,
        'cases': cases,
    }, status=status.HTTP_200_OK)


@api_view(['GET', 'POST'])
def accounts_invoices_list(request):
    user_id, auth_err = _require_accounts_access(request)
    if auth_err:
        return auth_err

    from decimal import Decimal, InvalidOperation
    from datetime import datetime
    from django.db import transaction
    from django.db.models import Q
    from django.utils.html import strip_tags
    from users.models import User, PartnerProfile

    if request.method == 'GET':
        qs = PartnerInvoice.objects.prefetch_related('items').select_related('partner_user', 'partner_profile').all().order_by('-invoice_date', '-id')
        partner_id = request.query_params.get('partner_id')
        if partner_id:
            qs = qs.filter(Q(partner_user_id=partner_id) | Q(partner_profile_id=partner_id))
        status_param = request.query_params.get('status')
        if status_param and status_param.upper() != 'ALL':
            qs = qs.filter(status=status_param.upper())
        month_param = (request.query_params.get('month') or '').strip()
        if month_param:
            try:
                dt_m = datetime.strptime(month_param, '%Y-%m')
                qs = qs.filter(invoice_date__year=dt_m.year, invoice_date__month=dt_m.month)
            except ValueError:
                return Response({"Success": False, "Message": "month must be in YYYY-MM format."}, status=status.HTTP_400_BAD_REQUEST)
        search_q = request.query_params.get('search', '').strip()
        if search_q:
            qs = qs.filter(
                Q(invoice_number__icontains=search_q) |
                Q(buyer_name__icontains=search_q) |
                Q(payment_reference__icontains=search_q) |
                Q(partner_user__user_name__icontains=search_q)
            )

        from webportal_core.pagination import StandardResultsSetPagination
        paginator = StandardResultsSetPagination()
        page_qs = paginator.paginate_queryset(qs, request)
        serializer = PartnerInvoiceSerializer(page_qs, many=True)
        return paginator.get_paginated_response(serializer.data)

    elif request.method == 'POST':
        try:
            data = request.data
            partner_id = data.get('partner_profile') or data.get('partner_id')
            period_from_str = data.get('period_from')
            period_to_str = data.get('period_to')
            invoice_date_str = data.get('invoice_date')
            items_in = data.get('items', [])

            if not partner_id or not period_from_str or not period_to_str:
                return Response({"Success": False, "Message": "partner_id, period_from, and period_to are required."}, status=status.HTTP_400_BAD_REQUEST)
            if not isinstance(items_in, list) or len(items_in) == 0:
                return Response({"Success": False, "Message": "At least one invoice line item is required."}, status=status.HTTP_400_BAD_REQUEST)

            pp = PartnerProfile.objects.select_related('user').filter(
                Q(id=partner_id) | Q(user_id=partner_id)
            ).first()
            if not pp:
                return Response({"Success": False, "Message": "Partner billing profile not found."}, status=status.HTTP_404_NOT_FOUND)
            if pp.is_active is False:
                return Response({"Success": False, "Message": "This client is marked Inactive. Re-activate the client in Billing Profiles before generating invoices."}, status=status.HTTP_400_BAD_REQUEST)

            period_from = datetime.strptime(period_from_str, '%Y-%m-%d').date()
            period_to = datetime.strptime(period_to_str, '%Y-%m-%d').date()
            if period_from > period_to:
                return Response({"Success": False, "Message": "period_from cannot be after period_to."}, status=status.HTTP_400_BAD_REQUEST)

            invoice_date = datetime.strptime(invoice_date_str, '%Y-%m-%d').date() if invoice_date_str else timezone.localdate()

            # Validate all booking_ids belong to this partner, are Completed, and not double-billed
            billed_map = _get_billed_booking_map()
            all_submitted_bids = []
            for it in items_in:
                for bid in (it.get('booking_ids') or []):
                    bid_int = int(bid)
                    if bid_int in billed_map:
                        return Response({
                            "Success": False,
                            "Message": f"Booking #{bid_int} is already billed under invoice {billed_map[bid_int]}."
                        }, status=status.HTTP_400_BAD_REQUEST)
                    all_submitted_bids.append(bid_int)

            if all_submitted_bids:
                valid_count = SlotBookingMaster.objects.filter(
                    slot_booking_id__in=set(all_submitted_bids),
                    user_id=pp.user_id,
                ).exclude(is_active=False).exclude(status__iexact='Cancelled').count()
                if valid_count != len(set(all_submitted_bids)):
                    return Response({
                        "Success": False,
                        "Message": "One or more selected bookings are invalid, cancelled, or do not belong to this Partner."
                    }, status=status.HTTP_400_BAD_REQUEST)

            # Compute totals server-side (cannot be forged)
            taxable_value = Decimal('0.00')
            total_cases = 0
            clean_items = []
            for it in items_in:
                desc = strip_tags(str(it.get('description') or '')).strip()
                if not desc:
                    return Response({"Success": False, "Message": "Each line item must have a description."}, status=status.HTTP_400_BAD_REQUEST)
                amt_raw = Decimal(str(it.get('amount') if it.get('amount') not in (None, '') else 0))
                unit_raw = Decimal(str(it.get('unit_rate') if it.get('unit_rate') not in (None, '') else 0))
                if not amt_raw.is_finite() or not unit_raw.is_finite():
                    return Response({"Success": False, "Message": "Amounts and unit rates must be finite numbers."}, status=status.HTTP_400_BAD_REQUEST)
                amt = amt_raw.quantize(Decimal('0.01'))
                unit_rate = unit_raw.quantize(Decimal('0.01'))
                cnt = int(it.get('cases_count') if it.get('cases_count') not in (None, '') else 0)
                if amt < 0 or unit_rate < 0 or cnt < 0:
                    return Response({"Success": False, "Message": "Amounts, rates, and case counts cannot be negative."}, status=status.HTTP_400_BAD_REQUEST)
                taxable_value += amt
                total_cases += cnt
                clean_items.append({
                    'service_group_id': it.get('service_group_id') or it.get('service_group'),
                    'description': desc,
                    'cases_count': cnt,
                    'period_label': strip_tags(str(it.get('period_label') or '')).strip(),
                    'unit_rate': unit_rate,
                    'amount': amt,
                    'booking_ids': [int(b) for b in (it.get('booking_ids') or [])],
                })

            gst_raw = Decimal(str(data.get('gst_rate') if data.get('gst_rate') not in (None, '') else (18 if pp.is_gst_applicable else 0)))
            if not gst_raw.is_finite():
                return Response({"Success": False, "Message": "Invalid GST rate."}, status=status.HTTP_400_BAD_REQUEST)
            gst_rate = gst_raw.quantize(Decimal('0.01'))
            if gst_rate < 0 or gst_rate > 28:
                return Response({"Success": False, "Message": "GST rate must be between 0 and 28%."}, status=status.HTTP_400_BAD_REQUEST)

            tax_amount = (taxable_value * gst_rate / Decimal('100')).quantize(Decimal('0.01'))
            total_amount = (taxable_value + tax_amount).quantize(Decimal('0.01'))
            words = amount_to_inr_words(total_amount)

            req_inv_no = strip_tags(str(data.get('invoice_number') or '')).strip()
            invoice_number = req_inv_no if req_inv_no else generate_u4rad_invoice_number(pp.invoice_prefix, invoice_date)
            if PartnerInvoice.objects.filter(invoice_number=invoice_number).exists():
                return Response({"Success": False, "Message": f"Invoice number '{invoice_number}' already exists."}, status=status.HTTP_400_BAD_REQUEST)

            inv_status = str(data.get('status') or 'ISSUED').strip().upper()
            if inv_status not in ['DRAFT', 'ISSUED']:
                inv_status = 'ISSUED'

            def _opt_date(val):
                if not val:
                    return None
                return datetime.strptime(str(val), '%Y-%m-%d').date()

            creator = User.objects.filter(id=user_id).first()

            with transaction.atomic():
                # Acquire row-level lock on PartnerProfile and re-verify bookings to block concurrent double-billing
                PartnerProfile.objects.select_for_update().filter(id=pp.id).first()
                locked_billed = _get_billed_booking_map()
                for bid_int in all_submitted_bids:
                    if bid_int in locked_billed:
                        return Response({
                            "Success": False,
                            "Message": f"Booking #{bid_int} is already billed under invoice {locked_billed[bid_int]}."
                        }, status=status.HTTP_400_BAD_REQUEST)

                buyer_addr_parts = [pp.billing_address]
                if pp.city:
                    buyer_addr_parts.append(pp.city)
                full_buyer_addr = ", ".join([p for p in buyer_addr_parts if p])

                inv = PartnerInvoice.objects.create(
                    invoice_number=invoice_number,
                    partner_profile=pp,
                    partner_user=pp.user,
                    invoice_date=invoice_date,
                    period_from=period_from,
                    period_to=period_to,
                    buyer_name=strip_tags(str(data.get('buyer_name') or pp.company_name)).strip(),
                    buyer_address=strip_tags(str(data.get('buyer_address') or full_buyer_addr)).strip(),
                    buyer_state_name=strip_tags(str(data.get('buyer_state_name') or pp.state_name or '')).strip(),
                    buyer_state_code=strip_tags(str(data.get('buyer_state_code') or pp.state_code or pp.pincode or '')).strip(),
                    buyer_pan=pp.pan_number or '',
                    buyer_gst=pp.gst_number or '',
                    payment_terms=strip_tags(str(data.get('payment_terms') or pp.payment_terms or '15 Days')).strip(),
                    delivery_note=strip_tags(str(data.get('delivery_note') or '')).strip(),
                    supplier_ref=strip_tags(str(data.get('supplier_ref') or '')).strip(),
                    other_references=strip_tags(str(data.get('other_references') or '')).strip(),
                    buyers_order_no=strip_tags(str(data.get('buyers_order_no') or '')).strip(),
                    buyers_order_date=_opt_date(data.get('buyers_order_date')),
                    despatch_doc_no=strip_tags(str(data.get('despatch_doc_no') or '')).strip(),
                    delivery_note_date=_opt_date(data.get('delivery_note_date')),
                    despatched_through=strip_tags(str(data.get('despatched_through') or '')).strip(),
                    destination=strip_tags(str(data.get('destination') or '')).strip(),
                    terms_of_delivery=strip_tags(str(data.get('terms_of_delivery') or '')).strip(),
                    pricing_mode=strip_tags(str(data.get('pricing_mode') or 'booking_net_amount')).strip(),
                    taxable_value=taxable_value,
                    gst_rate=gst_rate,
                    tax_amount=tax_amount,
                    total_amount=total_amount,
                    amount_in_words=words,
                    total_cases=total_cases,
                    status=inv_status,
                    notes=strip_tags(str(data.get('notes') or '')).strip(),
                    created_by=creator,
                )

                for ci in clean_items:
                    sg_obj = ServiceGroup.objects.filter(service_group_id=ci['service_group_id']).first() if ci['service_group_id'] else None
                    PartnerInvoiceLineItem.objects.create(
                        invoice=inv,
                        service_group=sg_obj,
                        description=ci['description'],
                        cases_count=ci['cases_count'],
                        period_label=ci['period_label'],
                        unit_rate=ci['unit_rate'],
                        amount=ci['amount'],
                        booking_ids=ci['booking_ids'],
                    )

            return Response({
                "Success": True,
                "Message": f"Invoice {inv.invoice_number} generated successfully.",
                "invoice": PartnerInvoiceSerializer(inv).data
            }, status=status.HTTP_201_CREATED)
        except (ValueError, InvalidOperation) as ve:
            return Response({"Success": False, "Message": f"Invalid input format: {str(ve)}"}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"Success": False, "Message": f"Failed to generate invoice: {str(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET', 'PATCH', 'DELETE'])
def accounts_invoice_detail(request, id):
    _, auth_err = _require_accounts_access(request)
    if auth_err:
        return auth_err

    from decimal import Decimal, InvalidOperation
    from datetime import datetime
    from django.utils.html import strip_tags

    inv = PartnerInvoice.objects.prefetch_related('items').select_related('partner_user', 'partner_profile').filter(id=id).first()
    if not inv:
        return Response({"Success": False, "Message": "Invoice not found."}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response({"Success": True, "invoice": PartnerInvoiceSerializer(inv).data}, status=status.HTTP_200_OK)

    elif request.method == 'PATCH':
        try:
            data = request.data
            if 'paid_amount' in data and data['paid_amount'] is not None and data['paid_amount'] != '':
                paid_raw = Decimal(str(data['paid_amount']))
                if not paid_raw.is_finite():
                    return Response({"Success": False, "Message": "Paid amount must be a finite number."}, status=status.HTTP_400_BAD_REQUEST)
                paid_val = paid_raw.quantize(Decimal('0.01'))
                if paid_val < 0:
                    return Response({"Success": False, "Message": "Paid amount cannot be negative."}, status=status.HTTP_400_BAD_REQUEST)
                inv.paid_amount = paid_val
                if inv.status != 'CANCELLED':
                    if paid_val >= inv.total_amount and inv.total_amount > 0:
                        inv.status = 'PAID'
                    elif paid_val > 0:
                        inv.status = 'PARTIALLY_PAID'

            if 'status' in data and data['status']:
                new_st = str(data['status']).strip().upper()
                if new_st in dict(PartnerInvoice.STATUS_CHOICES):
                    inv.status = new_st
                    if new_st == 'PAID' and (inv.paid_amount or 0) == 0:
                        inv.paid_amount = inv.total_amount
                        if not inv.paid_date:
                            inv.paid_date = timezone.localdate()

            if 'paid_date' in data:
                inv.paid_date = datetime.strptime(str(data['paid_date']), '%Y-%m-%d').date() if data['paid_date'] else None
            if 'payment_reference' in data:
                inv.payment_reference = strip_tags(str(data['payment_reference'] or '')).strip()
            if 'notes' in data:
                inv.notes = strip_tags(str(data['notes'] or '')).strip()

            inv.save()
            return Response({
                "Success": True,
                "Message": f"Invoice {inv.invoice_number} updated.",
                "invoice": PartnerInvoiceSerializer(inv).data
            }, status=status.HTTP_200_OK)
        except (ValueError, InvalidOperation) as ve:
            return Response({"Success": False, "Message": f"Invalid payment value: {str(ve)}"}, status=status.HTTP_400_BAD_REQUEST)

    elif request.method == 'DELETE':
        if inv.status in ['ISSUED', 'PAID', 'PARTIALLY_PAID']:
            return Response({
                "Success": False,
                "Message": "Issued or Paid invoices cannot be deleted; mark the invoice as Cancelled instead to preserve financial audit records."
            }, status=status.HTTP_400_BAD_REQUEST)
        inv.delete()
        return Response({"Success": True, "Message": "Draft invoice deleted."}, status=status.HTTP_200_OK)


@api_view(['GET'])
def accounts_invoice_cases(request, id):
    """Returns the itemized billed patient list (Date, Patient Name, Services, Partner Rate) for an invoice."""
    _, auth_err = _require_accounts_access(request)
    if auth_err:
        return auth_err

    from users.models import PartnerServiceRate

    inv = PartnerInvoice.objects.prefetch_related('items').select_related('partner_profile', 'partner_user').filter(id=id).first()
    if not inv:
        return Response({"Success": False, "Message": "Invoice not found."}, status=status.HTTP_404_NOT_FOUND)

    booking_ids = []
    seen_bids = set()
    for item in inv.items.all():
        for bid in (item.booking_ids or []):
            try:
                bid_int = int(bid)
                if bid_int not in seen_bids:
                    seen_bids.add(bid_int)
                    booking_ids.append(bid_int)
            except (TypeError, ValueError):
                pass

    if not booking_ids:
        return Response({
            "Success": True,
            "invoice_number": inv.invoice_number,
            "buyer_name": inv.buyer_name,
            "pricing_mode": inv.pricing_mode,
            "cases": []
        }, status=status.HTTP_200_OK)

    rates = PartnerServiceRate.objects.filter(partner_profile=inv.partner_profile, is_active=True)
    svc_rate_map = {r.service_id: r.fixed_rate for r in rates if r.service_id}
    grp_rate_map = {r.service_group_id: r.fixed_rate for r in rates if not r.service_id and r.service_group_id}

    bookings_qs = SlotBookingMaster.objects.select_related('patient', 'service_group').filter(
        slot_booking_id__in=booking_ids,
        user_id=inv.partner_user_id
    ).order_by('slot_booking_datetime', 'created_date', 'slot_booking_id')

    cases = []
    for b in bookings_qs:
        b_net, booking_partner_total, service_names, _ = _compute_booking_rate_breakdown(
            b, svc_rate_map, grp_rate_map
        )
        visit_dt = b.slot_booking_datetime or b.created_date
        effective_rate = booking_partner_total if inv.pricing_mode == 'partner_fixed_rate' else b_net
        cases.append({
            'booking_id': b.slot_booking_id,
            'date': localtime(visit_dt).strftime('%Y-%m-%d') if visit_dt else '',
            'patient_name': b.patient.patient_name if b.patient and b.patient.patient_name else (b.patient_name or 'N/A'),
            'services': ", ".join(service_names) if service_names else 'N/A',
            'net_amount': float(b_net),
            'partner_rate_amount': float(booking_partner_total),
            'partner_rate': float(effective_rate),
        })

    return Response({
        "Success": True,
        "invoice_number": inv.invoice_number,
        "buyer_name": inv.buyer_name,
        "pricing_mode": inv.pricing_mode,
        "cases": cases,
    }, status=status.HTTP_200_OK)
