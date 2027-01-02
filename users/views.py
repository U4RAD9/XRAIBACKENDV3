from rest_framework import viewsets, filters
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from webportal_core.pagination import StandardResultsSetPagination
from rest_framework.response import Response
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes, action
from rest_framework.permissions import AllowAny
from rest_framework.throttling import AnonRateThrottle
from django.conf import settings

class OTPRateThrottle(AnonRateThrottle):
    scope = 'otp_requests'

class AuthRateThrottle(AnonRateThrottle):
    scope = 'auth_attempts'

import datetime
import random
import traceback
import requests
import threading
import csv
from django.http import HttpResponse
from django.db.models import Q
from django.utils import timezone
from django.core.mail import EmailMultiAlternatives

def send_sms_background(url, headers, payload):
    try:
        requests.post(url, headers=headers, json=payload, timeout=5)
    except Exception as e:
        print(f"Error sending SMS: {e}")

from user_type.models import UserType
from .serializers import (
    UserSerializer, UserLocationHistorySerializer, DPDPConsentLogSerializer,
    TechnicianOnboardingSerializer, PartnerProfileSerializer, PartnerServiceRateSerializer,
    ContactInquirySerializer, ServiceProviderSerializer, build_service_provider_card_dict
)
from otp_master.models import OtpMaster
from .models import (
    User, UserLocationHistory, DPDPConsentLog, generate_consent_id,
    ConsultantExamResponse, TechnicianOnboarding, PartnerProfile, PartnerServiceRate,
    ContactInquiry, ServiceProvider
)

from django.core.cache import cache


def _validate_and_rename_image_file(img_file, label='image'):
    """Validate uploaded JPG/PNG/WEBP file <= 10MB and assign a safe UUID filename."""
    import os
    import uuid
    if not img_file:
        return None
    if img_file.size > 10 * 1024 * 1024:
        return f'{label} exceeds 10MB limit.'
    allowed_img_exts = {'.jpg', '.jpeg', '.png', '.webp'}
    ext = os.path.splitext(img_file.name or '')[1].lower()
    if not ext and hasattr(img_file, 'content_type'):
        ct = str(getattr(img_file, 'content_type', '')).lower()
        if 'jpeg' in ct or 'jpg' in ct:
            ext = '.jpg'
        elif 'png' in ct:
            ext = '.png'
        elif 'webp' in ct:
            ext = '.webp'
    if ext not in allowed_img_exts:
        return f'Invalid image format for {label}. Allowed: JPG, PNG, WEBP.'
    img_file.name = f"{uuid.uuid4().hex}{ext}"
    return None


def _is_otp_locked(mobile):
    if not mobile:
        return False
    return bool(cache.get(f"otp_locked:{mobile}"))

def _record_otp_failure(mobile):
    if not mobile:
        return
    key = f"otp_fail:{mobile}"
    fails = cache.get(key, 0) + 1
    cache.set(key, fails, timeout=900)
    if fails >= 5:
        cache.set(f"otp_locked:{mobile}", True, timeout=900)
        OtpMaster.objects.filter(mobile=mobile).delete()

def _clear_otp_failures(mobile):
    if not mobile:
        return
    cache.delete(f"otp_fail:{mobile}")
    cache.delete(f"otp_locked:{mobile}")

@api_view(['GET'])
@permission_classes([AllowAny])
def verify_session(request):
    """
    Derives the authenticated identity and role strictly from the server-signed Bearer token
    and verifies the user is still active in the database (VAPT-04 UI role enforcement).
    """
    from django.core import signing
    auth_header = request.headers.get('Authorization', '')
    if not auth_header.startswith('Bearer '):
        return Response({"Success": False, "authenticated": False, "Message": "Authentication token required."}, status=status.HTTP_401_UNAUTHORIZED)

    token = auth_header.split(' ', 1)[1].strip()
    try:
        user_info = signing.loads(token, max_age=86400 * 7)
    except (signing.BadSignature, signing.SignatureExpired):
        return Response({"Success": False, "authenticated": False, "Message": "Invalid or expired session token."}, status=status.HTTP_401_UNAUTHORIZED)

    user_id = user_info.get('UserID')
    if not user_id:
        return Response({"Success": False, "authenticated": False, "Message": "Malformed token."}, status=status.HTTP_401_UNAUTHORIZED)

    user = User.objects.select_related('user_type').filter(id=user_id).first()
    if not user or not user.is_active:
        return Response({"Success": False, "authenticated": False, "Message": "Account not found or inactive."}, status=status.HTTP_401_UNAUTHORIZED)

    role_name = user.user_type.user_type_name if user.user_type else 'Patient'
    return Response({
        "Success": True,
        "authenticated": True,
        "UserID": user.id,
        "UserName": user.user_name,
        "FullName": user.full_name or user.user_name,
        "UserType": role_name,
    }, status=status.HTTP_200_OK)

class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.all().order_by('-id')
    serializer_class = UserSerializer
    pagination_class = StandardResultsSetPagination
    filter_backends = [filters.SearchFilter]
    search_fields = ['user_name', 'mobile_number', 'full_name', 'email']

    def get_queryset(self):
        qs = super().get_queryset().select_related('user_type')
        user_info = getattr(self.request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        logged_in_user_id = user_info.get('UserID')
        user_type_param = (self.request.query_params.get('user_type') or '').strip()
        tech_admin_tech_lookup = (
            u_type in ['technician admin', 'technician_admin']
            and self.request.method == 'GET'
            and user_type_param.lower() == 'technician'
        )

        if u_type in ['admin', 'superadmin'] or tech_admin_tech_lookup:
            pass # Admins have full user directory access; Technician Admin can read Technicians for filters
        elif u_type in ['consultant admin', 'consultant_admin', 'consultantadmin']:
            # Consultant Admin strictly sees Consultant and Consultant Admin user accounts
            qs = qs.filter(user_type__user_type_name__in=['Consultant', 'Consultant Admin'])
        else:
            # All other roles (including Technician Admin, Patients, Technicians, Partners) can only view their own user account
            if logged_in_user_id:
                qs = qs.filter(id=logged_in_user_id)
            else:
                qs = qs.none()

        can_filter_directory = u_type in [
            'admin', 'superadmin', 'consultant admin', 'consultant_admin', 'consultantadmin'
        ] or tech_admin_tech_lookup

        if can_filter_directory:
            if user_type_param and user_type_param.lower() != 'all':
                qs = qs.filter(user_type__user_type_name__iexact=user_type_param)

            is_active_param = (self.request.query_params.get('is_active') or '').strip().lower()
            if is_active_param in ['true', '1', 'active']:
                qs = qs.filter(is_active=True)
            elif is_active_param in ['false', '0', 'inactive']:
                qs = qs.filter(is_active=False)

            gender_param = (self.request.query_params.get('gender') or '').strip()
            if gender_param and gender_param.lower() != 'all':
                qs = qs.filter(gender__iexact=gender_param)

            from_date = (self.request.query_params.get('from_date') or '').strip()
            if from_date:
                qs = qs.filter(added_date__date__gte=from_date)

            to_date = (self.request.query_params.get('to_date') or '').strip()
            if to_date:
                qs = qs.filter(added_date__date__lte=to_date)

        return qs

    def _prepare_data(self, data):
        data = data.copy()
        user_info = getattr(self.request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()

        user_type_name = data.pop('userType', None)
        if type(user_type_name) is list:
            user_type_name = user_type_name[0]
            
        if user_type_name:
            # Only administrators can assign or alter userType (VAPT-04)
            if u_type in ['admin', 'superadmin', 'consultant admin', 'consultant_admin', 'consultantadmin']:
                user_type = UserType.objects.filter(user_type_name=user_type_name).first()
                if not user_type:
                    user_type = UserType.objects.create(user_type_name=user_type_name)
                data['user_type'] = user_type.user_type_id
            
        # Secure password hashing (VAPT-08)
        if 'password' in data and data['password']:
            from django.contrib.auth.hashers import make_password
            data['password'] = make_password(data['password'])
            data['mpin'] = '' # Never store plaintext mpin
        elif 'password' in data and not data['password']:
            data.pop('password', None)
            data.pop('mpin', None)

        from django.utils.html import strip_tags
        if 'username' in data:
            data['user_name'] = strip_tags(str(data['username'])).strip()
        if 'fullName' in data and data['fullName']:
            data['full_name'] = strip_tags(str(data['fullName'])).strip()
        elif 'full_name' not in data and 'username' in data:
            data['full_name'] = strip_tags(str(data['username'])).strip()
        if 'mobile' in data:
            data['mobile_number'] = str(data['mobile']).strip()
        if 'isActive' in data and 'is_active' not in data:
            data['is_active'] = data.pop('isActive')
            
        return data

    def create(self, request, *args, **kwargs):
        user_info = getattr(request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        
        # Enforce function-level authorization: Only Master Admins and Consultant Admin can create users (VAPT-04)
        allowed_creators = ['admin', 'superadmin', 'consultant admin', 'consultant_admin', 'consultantadmin']
        if u_type not in allowed_creators:
            return Response({"Success": False, "Message": "Access denied. Only administrators can create users via user management."}, status=status.HTTP_403_FORBIDDEN)

        if u_type in ['consultant admin', 'consultant_admin', 'consultantadmin']:
            req_type = request.data.get('userType')
            if req_type and req_type not in ['Consultant', 'Consultant Admin']:
                return Response({"Success": False, "Message": "Consultant Admin can only manage Consultant accounts."}, status=status.HTTP_403_FORBIDDEN)

        data = self._prepare_data(request.data)
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def update(self, request, *args, **kwargs):
        user_info = getattr(request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        logged_in_user_id = user_info.get('UserID')
        instance = self.get_object()

        allowed_admins = ['admin', 'superadmin', 'consultant admin', 'consultant_admin', 'consultantadmin']
        if u_type not in allowed_admins and instance.id != logged_in_user_id:
            return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        if u_type in ['consultant admin', 'consultant_admin', 'consultantadmin']:
            req_type = request.data.get('userType')
            if req_type and req_type not in ['Consultant', 'Consultant Admin']:
                return Response({"Success": False, "Message": "Consultant Admin can only manage Consultant accounts."}, status=status.HTTP_403_FORBIDDEN)

        partial = kwargs.pop('partial', False)
        data = self._prepare_data(request.data)

        # Prevent non-admins from escalating user_type, modifying is_active, or spoofing identity phone/username (VAPT-04/IDOR)
        if u_type not in ['admin', 'superadmin']:
            data.pop('user_type', None)
            data.pop('is_active', None)
            data.pop('mobile_number', None)
            data.pop('user_name', None)

        serializer = self.get_serializer(instance, data=data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        user_info = getattr(request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        instance = self.get_object()

        if u_type in ['admin', 'superadmin']:
            pass
        elif u_type in ['consultant admin', 'consultant_admin', 'consultantadmin']:
            target_role = (instance.user_type.user_type_name if instance.user_type else '').strip().lower()
            if target_role not in ['consultant', 'consultant admin']:
                return Response({"Success": False, "Message": "Consultant Admin can only delete Consultant accounts."}, status=status.HTTP_403_FORBIDDEN)
        else:
            return Response({"Success": False, "Message": "Access denied. Only administrators can delete user accounts."}, status=status.HTTP_403_FORBIDDEN)

        return super().destroy(request, *args, **kwargs)

@api_view(['POST'])
@throttle_classes([OTPRateThrottle])
@permission_classes([AllowAny])
def send_otp(request):
    mobile = request.data.get('mobile')
    if not mobile:
        return Response({"StatusCode": False, "Message": "Mobile number required"}, status=status.HTTP_400_BAD_REQUEST)
    
    if User.objects.filter(mobile_number=mobile).exists():
        return Response({"StatusCode": False, "Message": "User with this mobile number already exist."}, status=status.HTTP_200_OK)
    
    otp_val = str(random.randint(100000, 999999))
    try:
        OtpMaster.objects.create(otp=otp_val, mobile=mobile, otp_datetime=timezone.now())
        
        # Send SMS via Fast2SMS asynchronously
        url = "https://www.fast2sms.com/dev/bulkV2"
        headers = {
            "authorization": settings.FAST2SMS_API_KEY,
            "Content-Type": "application/json"
        }
        payload = {
            "route": "dlt",
            "sender_id": "XRAIHD",
            "message": "204046",
            "variables_values": otp_val,
            "numbers": mobile
        }
        threading.Thread(target=send_sms_background, args=(url, headers, payload)).start()
        
        return Response({"StatusCode": True, "Message": f"OTP has been sent to {mobile}. Please verify your OTP to complete registration."}, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({"StatusCode": False, "Message": str(e)}, status=status.HTTP_200_OK)

@api_view(['POST'])
@throttle_classes([OTPRateThrottle])
@permission_classes([AllowAny])
def verify_otp(request):
    mobile = str(request.data.get('mobile', '')).strip()
    otp = str(request.data.get('otp', '')).strip()
    if not mobile or not otp:
        return Response({"Success": False, "StatusCode": False, "Message": "Mobile number and OTP are required."}, status=status.HTTP_400_BAD_REQUEST)

    if _is_otp_locked(mobile):
        return Response({"Success": False, "StatusCode": False, "Message": "Too many failed OTP attempts. Please wait 15 minutes before trying again."}, status=status.HTTP_429_TOO_MANY_REQUESTS)
    
    fifteen_minutes_ago = timezone.now() - datetime.timedelta(minutes=15)
    latest_otp = OtpMaster.objects.filter(
        mobile=mobile,
        otp_datetime__gte=fifteen_minutes_ago
    ).order_by('-otp_id').first()

    if latest_otp and str(latest_otp.otp).strip() == otp:
        import uuid
        from django.core import signing
        token_nonce = uuid.uuid4().hex
        verification_token = signing.dumps({
            "mobile": mobile,
            "purpose": "signup_verification",
            "nonce": token_nonce,
            "ts": timezone.now().timestamp()
        }, salt="xrai_otp_verify_salt")

        return Response({
            "Success": True,
            "StatusCode": True,
            "Message": "OTP verified successfully.",
            "verification_token": verification_token
        }, status=status.HTTP_200_OK)

    _record_otp_failure(mobile)
    return Response({"Success": False, "StatusCode": False, "Message": "Invalid or expired OTP."}, status=status.HTTP_400_BAD_REQUEST)

CLAUSE_DESCRIPTIONS = {
    'a': 'I have read and understood this Notice and Request for Consent.',
    'b': 'I consent to U4RAD Technologies and its brand XRAi Digital collecting and Processing my personal and health data for the purposes in Section 2, except research and internal marketing, which need my separate consent below.',
    'c': 'I understand that if my test is sponsored by an employer or insurer, my result will be shared with that sponsor.',
    'd': 'I am 18 or older, or I am the parent / guardian giving consent on behalf of a minor.',
    'e': 'I agree to receive service communications (results, appointment updates) by phone, SMS, email or WhatsApp.',
    'f': 'Research: my de-identified data may be used for research and to improve clinical outcomes and our data models.',
    'g': 'Offers: XRAi Digital may use my data only for internal marketing of test discounts and offers. My data will NOT be shared with any third party for marketing.',
    'h': 'Longer retention: my reports and images may be kept beyond the period required by law, so doctors can compare my future tests with earlier ones.',
}

def format_consented_purposes(consent_record):
    required_in = consent_record.get('required', {}) if isinstance(consent_record, dict) else {}
    optional_in = consent_record.get('optional', {}) if isinstance(consent_record, dict) else {}

    required_out = {}
    for k in ['a', 'b', 'c', 'd', 'e']:
        desc = CLAUSE_DESCRIPTIONS[k]
        val = required_in.get(k) if k in required_in else required_in.get(desc, True)
        required_out[desc] = bool(val)

    optional_out = {}
    for k in ['f', 'g', 'h']:
        desc = CLAUSE_DESCRIPTIONS[k]
        val = optional_in.get(k) if k in optional_in else optional_in.get(desc, True)
        optional_out[desc] = bool(val)

    return {
        'required': required_out,
        'optional': optional_out
    }

@api_view(['POST'])
@throttle_classes([AuthRateThrottle])
@permission_classes([AllowAny])
def signup(request):
    try:
        import re
        from django.contrib.auth.hashers import make_password
        from django.utils.html import strip_tags
        from django.core import signing

        mobile = str(request.data.get('MobileNumber', '')).strip()
        mpin = str(request.data.get('MPIN', '')).strip()
        full_name = strip_tags(str(request.data.get('FullName', '') or '')).strip()
        email = str(request.data.get('Email', '') or '').strip()
        gender = str(request.data.get('Gender', '') or '').strip().upper()
        raw_age = request.data.get('Age')
        otp = str(request.data.get('otp', '') or '').strip()
        verification_token = request.data.get('verification_token')
        consent_record = request.data.get('consentRecord', {})

        # 1. Validate Mobile Number (Required)
        if not mobile or not re.match(r'^\+?[0-9]{10,15}$', mobile):
            return Response({"Success": False, "Message": "A valid 10-digit mobile number is required."}, status=status.HTTP_400_BAD_REQUEST)

        # 2. Validate Full Name (Required)
        if not full_name:
            return Response({"Success": False, "Message": "Full name is required."}, status=status.HTTP_400_BAD_REQUEST)

        # 3. Validate Password / MPIN (Optional: only validate length if provided)
        if mpin and len(mpin) < 4:
            return Response({"Success": False, "Message": "Password / MPIN must be at least 4 characters if provided."}, status=status.HTTP_400_BAD_REQUEST)

        # 4. Validate Age (Optional; VAPT-19: reject invalid / negative ages when provided)
        age = None
        if raw_age is not None and str(raw_age).strip() != '':
            try:
                age_val = int(raw_age)
                if age_val < 1 or age_val > 125:
                    return Response({"Success": False, "Message": "Invalid age. Age must be a positive number between 1 and 125."}, status=status.HTTP_400_BAD_REQUEST)
                age = age_val
            except (ValueError, TypeError):
                return Response({"Success": False, "Message": "Age must be a valid integer number."}, status=status.HTTP_400_BAD_REQUEST)

        # 4. Check if User Already Exists
        if User.objects.filter(mobile_number=mobile).exists():
            return Response({"Success": False, "Message": "User with this mobile number already exists. Please login."}, status=status.HTTP_400_BAD_REQUEST)

        # 5. Server-Side OTP & Verification Check (VAPT-02: OTP authentication bypass prevention)
        if _is_otp_locked(mobile):
            return Response({
                "Success": False,
                "Message": "Too many failed OTP attempts. Please wait 15 minutes before trying again."
            }, status=status.HTTP_429_TOO_MANY_REQUESTS)

        otp_verified = False
        fifteen_minutes_ago = timezone.now() - datetime.timedelta(minutes=15)

        if otp:
            matching_otp_record = OtpMaster.objects.filter(
                mobile=mobile,
                otp=otp,
                otp_datetime__gte=fifteen_minutes_ago
            ).order_by('-otp_id').first()
            if matching_otp_record:
                otp_verified = True

        token_nonce = None
        if not otp_verified and verification_token:
            try:
                token_data = signing.loads(verification_token, salt="xrai_otp_verify_salt", max_age=900)
                token_nonce = token_data.get('nonce')
                already_used = bool(token_nonce and cache.get(f"otp_nonce_used:{token_nonce}"))
                if not already_used and token_data.get('mobile') == mobile and token_data.get('purpose') == 'signup_verification':
                    otp_verified = True
            except (signing.BadSignature, signing.SignatureExpired):
                otp_verified = False

        if not otp_verified:
            _record_otp_failure(mobile)
            return Response({
                "Success": False,
                "Message": "Invalid or expired OTP. Please verify your mobile number with a valid OTP to complete registration."
            }, status=status.HTTP_400_BAD_REQUEST)

        # Invalidate OTPs and single-use verification token immediately to prevent replay attacks
        OtpMaster.objects.filter(mobile=mobile).delete()
        if token_nonce:
            cache.set(f"otp_nonce_used:{token_nonce}", True, timeout=960)
        _clear_otp_failures(mobile)

        # Sanitize Gender
        if gender not in ['MALE', 'FEMALE', 'OTHER']:
            gender = 'OTHER' if gender else None

        user_type = UserType.objects.filter(user_type_name="Patient").first()
        if not user_type:
            user_type = UserType.objects.create(user_type_name="Patient")

        # Hash password securely using PBKDF2 when provided; otherwise set unusable password for OTP-only accounts (VAPT-08)
        hashed_password = make_password(mpin) if mpin else make_password(None)

        user = User.objects.create(
            user_type=user_type,
            user_name=mobile,
            mobile_number=mobile,
            password=hashed_password,
            mpin='', # Plaintext MPIN is never stored
            full_name=full_name,
            email=email or None,
            gender=gender,
            age=age
        )

        # Sync any existing Operations-created Patient/Booking records for this mobile & ensure starter profile
        starter_patient = None
        try:
            from patients.sync import sync_patient_records_for_user, ensure_patient_profile_for_user
            sync_patient_records_for_user(user)
            starter_patient = ensure_patient_profile_for_user(user)
        except Exception as sync_err:
            print(f"Error syncing patient records on signup: {sync_err}")

        # Record DPDP Consent Audit Trail
        consent_id = None
        try:
            shared_otp_val = otp or 'VERIFIED'
            consent_ts = timezone.now()
            if isinstance(consent_record, dict) and consent_record.get('timestamp'):
                try:
                    from django.utils.dateparse import parse_datetime
                    parsed = parse_datetime(consent_record.get('timestamp'))
                    if parsed:
                        consent_ts = parsed
                except Exception:
                    pass

            notice_version = consent_record.get('noticeVersion', 'DPDP-1.0') if isinstance(consent_record, dict) else 'DPDP-1.0'
            consented_purposes = format_consented_purposes(consent_record)

            consent_log = DPDPConsentLog.objects.create(
                consent_id=generate_consent_id(),
                user=user,
                patient_id=user.id,
                patient_number=mobile,
                full_name=full_name,
                email=email or '',
                shared_otp=shared_otp_val,
                notice_version=notice_version,
                notice_title='Digital Personal Data Protection Act, 2023 Consent Notice',
                consent_timestamp=consent_ts,
                status='ACTIVE',
                consented_purposes=consented_purposes,
                consent_statement="I hereby consent to collection and processing of my data for availing Diagnostic Services and relevant services in the manner described in the notice here.",
                metadata={
                    'channel': 'web_patient_registration',
                    'gender': gender,
                    'age': age
                }
            )
            consent_id = consent_log.consent_id
        except Exception as consent_err:
            print(f"Error saving DPDP consent log: {consent_err}")

        auth_data = _build_auth_payload(user)
        return Response({
            "Success": True,
            "Message": "User registered successfully",
            "ConsentID": consent_id,
            "StarterPatientID": starter_patient.patient_id if starter_patient else None,
            **auth_data,
        }, status=status.HTTP_201_CREATED)
    except Exception as e:
        return Response({"Success": False, "Message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

@api_view(['POST'])
@throttle_classes([AuthRateThrottle])
@permission_classes([AllowAny])
def authenticate_user(request):
    mobile_or_username = request.data.get('MobileNumber') or request.data.get('username')
    mpin = request.data.get('MPIN') or request.data.get('password')

    if not mobile_or_username or not mpin:
        return Response({"Success": False, "message": "Username / Mobile number and password are required."}, status=status.HTTP_200_OK)

    try:
        from django.db import models
        from django.contrib.auth.hashers import check_password, make_password
        user = User.objects.filter(models.Q(mobile_number=mobile_or_username) | models.Q(user_name=mobile_or_username)).first()
        
        if not user:
            return Response({"Success": False, "message": "Mobile number or username is not registered."}, status=status.HTTP_200_OK)

        if not user.is_active:
            return Response({"Success": False, "message": "This account is inactive. Please contact administrator."}, status=status.HTTP_403_FORBIDDEN)

        # Check password with hash or fallback to legacy plaintext (and auto-migrate to hash)
        is_valid = False
        mpin_str = str(mpin).strip()
        if user.password and user.password.startswith('!'):
            return Response({
                "Success": False,
                "message": "No password is set for this account. Please use Login with OTP or Forgot Password to set one."
            }, status=status.HTTP_200_OK)
        if user.password and (user.password.startswith('pbkdf2_') or user.password.startswith('argon2') or user.password.startswith('bcrypt')):
            is_valid = check_password(mpin_str, user.password)
        elif user.mpin == mpin_str or user.password == mpin_str:
            is_valid = True
            # Seamless migration: upgrade legacy plaintext to salted hash!
            user.password = make_password(mpin_str)
            user.mpin = ''
            user.save(update_fields=['password', 'mpin'])

        if is_valid:
            try:
                from patients.sync import sync_patient_records_for_user
                sync_patient_records_for_user(user)
            except Exception as sync_err:
                print(f"Error syncing patient records on login: {sync_err}")

            auth_data = _build_auth_payload(user)
            return Response({
                "Success": True,
                "message": "User has been logged in successfully.",
                **auth_data,
            }, status=status.HTTP_200_OK)
        else:
            return Response({"Success": False, "message": "Invalid password or MPIN."}, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({"Success": False, "message": str(e)}, status=status.HTTP_200_OK)

@api_view(['POST'])
@throttle_classes([OTPRateThrottle])
@permission_classes([AllowAny])
def forget_mpin(request):
    mobile = request.data.get('mobile')
    if not mobile:
        return Response({"StatusCode": False, "Message": "Mobile number required"}, status=status.HTTP_400_BAD_REQUEST)
    
    if not User.objects.filter(mobile_number=mobile).exists():
        return Response({"StatusCode": False, "Message": "User does not exist with this mobile number."}, status=status.HTTP_200_OK)
    
    otp_val = str(random.randint(100000, 999999))
    try:
        OtpMaster.objects.create(otp=otp_val, mobile=mobile, otp_datetime=timezone.now())
        
        # Send SMS via Fast2SMS asynchronously
        url = "https://www.fast2sms.com/dev/bulkV2"
        headers = {
            "authorization": settings.FAST2SMS_API_KEY,
            "Content-Type": "application/json"
        }
        payload = {
            "route": "dlt",
            "sender_id": "XRAIHD",
            "message": "204045",
            "variables_values": otp_val,
            "numbers": mobile
        }
        threading.Thread(target=send_sms_background, args=(url, headers, payload)).start()

        return Response({"StatusCode": True, "Message": "OTP has been sent to your registered mobile number."}, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({"StatusCode": False, "Message": str(e)}, status=status.HTTP_200_OK)

@api_view(['GET', 'POST'])
@permission_classes([AllowAny])
def get_visitor_mpin(request):
    return Response({"StatusCode": False, "Message": "This endpoint is permanently disabled for security."}, status=status.HTTP_403_FORBIDDEN)

@api_view(['POST'])
@throttle_classes([AuthRateThrottle])
@permission_classes([AllowAny])
def employee_login(request):
    username = request.data.get('Username')
    password = request.data.get('Password')

    if not username or not password:
        return Response({"Success": False, "message": "Username and Password required."}, status=status.HTTP_200_OK)

    try:
        from django.contrib.auth.hashers import check_password, make_password
        user = User.objects.filter(user_name=username).first()
        if not user:
            return Response({"Success": False, "message": "Invalid username or password."}, status=status.HTTP_200_OK)

        if not user.is_active:
            return Response({"Success": False, "message": "This account is inactive. Please contact administrator."}, status=status.HTTP_403_FORBIDDEN)

        is_valid = False
        pwd_str = str(password).strip()
        if user.password and (user.password.startswith('pbkdf2_') or user.password.startswith('argon2') or user.password.startswith('bcrypt')):
            is_valid = check_password(pwd_str, user.password)
        elif user.password == pwd_str or user.mpin == pwd_str:
            is_valid = True
            # Upgrade legacy plaintext to salted hash!
            user.password = make_password(pwd_str)
            user.mpin = ''
            user.save(update_fields=['password', 'mpin'])

        if is_valid:
            try:
                from patients.sync import sync_patient_records_for_user
                sync_patient_records_for_user(user)
            except Exception as sync_err:
                print(f"Error syncing patient records on login: {sync_err}")

            from django.core import signing
            token_payload = {
                "UserID": user.id,
                "UserType": user.user_type.user_type_name
            }
            auth_token = signing.dumps(token_payload)

            return Response({
                "Success": True, 
                "message": "Logged in successfully.",
                "Token": auth_token,
                "UserType": user.user_type.user_type_name,
                "UserID": user.id,
                "UserName": user.user_name
            }, status=status.HTTP_200_OK)
        else:
            return Response({"Success": False, "message": "Invalid username or password."}, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({"Success": False, "message": "Authentication error."}, status=status.HTTP_200_OK)

@api_view(['POST'])
@throttle_classes([OTPRateThrottle])
@permission_classes([AllowAny])
def update_password(request):
    mobile = str(request.data.get('mobile') or '').strip()
    new_password = request.data.get('new_password')
    otp = str(request.data.get('otp') or '').strip()
    
    if not mobile or not new_password:
        return Response({"Success": False, "Message": "Mobile and New Password are required."}, status=status.HTTP_400_BAD_REQUEST)
    
    if not otp:
        return Response({"Success": False, "Message": "Valid OTP is required to reset password."}, status=status.HTTP_400_BAD_REQUEST)

    if _is_otp_locked(mobile):
        return Response({"Success": False, "Message": "Too many failed OTP attempts. Please wait 15 minutes before trying again."}, status=status.HTTP_429_TOO_MANY_REQUESTS)

    fifteen_minutes_ago = timezone.now() - datetime.timedelta(minutes=15)
    valid_otp = OtpMaster.objects.filter(
        mobile=mobile,
        otp=otp,
        otp_datetime__gte=fifteen_minutes_ago
    ).order_by('-otp_id').first()

    if not valid_otp:
        _record_otp_failure(mobile)
        return Response({"Success": False, "Message": "Invalid or expired OTP. Please verify again."}, status=status.HTTP_400_BAD_REQUEST)

    try:
        from django.contrib.auth.hashers import make_password
        user = User.objects.filter(mobile_number=mobile).first()
        if not user:
            return Response({"Success": False, "Message": "User not found."}, status=status.HTTP_404_NOT_FOUND)
        
        user.password = make_password(new_password)
        user.mpin = ''
        user.save(update_fields=['password', 'mpin'])

        # Delete all OTPs for this mobile to prevent re-use and clear failure counter
        OtpMaster.objects.filter(mobile=mobile).delete()
        _clear_otp_failures(mobile)

        return Response({"Success": True, "Message": "Password updated successfully."}, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({"Success": False, "Message": "Error updating password."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


def _build_auth_payload(user):
    """Build signed session token and standard user session fields for web/mobile login responses."""
    from django.core import signing
    role_name = user.user_type.user_type_name if getattr(user, 'user_type', None) else 'Patient'
    token_payload = {
        "UserID": user.id,
        "UserType": role_name,
    }
    return {
        "Token": signing.dumps(token_payload),
        "UserType": role_name,
        "UserID": user.id,
        "UserName": user.user_name,
        "FullName": user.full_name or user.user_name,
        "Age": user.age,
        "Gender": user.gender,
        "MobileNumber": user.mobile_number,
    }


@api_view(['POST'])
@throttle_classes([AuthRateThrottle])
@permission_classes([AllowAny])
def set_password(request):
    """
    Allow an authenticated user (signing Bearer token) to set an initial password after OTP signup,
    or update an existing password when current_password matches.
    """
    from django.core import signing
    from django.contrib.auth.hashers import check_password, is_password_usable, make_password

    auth_header = request.headers.get('Authorization', '')
    if not auth_header.startswith('Bearer '):
        return Response({"Success": False, "Message": "Authentication credentials were not provided."}, status=status.HTTP_401_UNAUTHORIZED)

    token = auth_header.split(' ', 1)[1].strip()
    try:
        user_info = signing.loads(token, max_age=86400 * 7)
    except (signing.BadSignature, signing.SignatureExpired):
        return Response({"Success": False, "Message": "Invalid or expired authentication token."}, status=status.HTTP_401_UNAUTHORIZED)

    user_id = user_info.get('UserID')
    user = User.objects.filter(id=user_id, is_active=True).first()
    if not user:
        return Response({"Success": False, "Message": "User not found or inactive."}, status=status.HTTP_404_NOT_FOUND)

    new_password = str(request.data.get('new_password') or '').strip()
    current_password = str(request.data.get('current_password') or '').strip()

    if len(new_password) < 4:
        return Response({"Success": False, "Message": "Password must be at least 4 characters."}, status=status.HTTP_400_BAD_REQUEST)

    if is_password_usable(user.password):
        if not current_password or not check_password(current_password, user.password):
            return Response({"Success": False, "Message": "Current password is required and must match to change an existing password."}, status=status.HTTP_400_BAD_REQUEST)

    user.password = make_password(new_password)
    user.mpin = ''
    user.save(update_fields=['password', 'mpin'])

    return Response({"Success": True, "Message": "Password saved successfully for future logins."}, status=status.HTTP_200_OK)

@api_view(['GET', 'POST'])
def tracking_api(request):
    from bookings.models import SlotBookingMaster

    user_info = getattr(request, 'user_info', {})
    token_user_type = str(user_info.get('UserType', '')).strip().lower()
    token_user_id = user_info.get('UserID')

    if not token_user_id:
        return Response({"Success": False, "Message": "Authentication required for location tracking."}, status=status.HTTP_401_UNAUTHORIZED)

    admin_roles = ['admin', 'superadmin', 'technician admin', 'technician_admin']

    if request.method == 'POST':
        slot_booking_id = request.data.get('slot_booking')
        if not slot_booking_id:
            return Response({"Success": False, "Message": "slot_booking is required."}, status=status.HTTP_400_BAD_REQUEST)

        booking = SlotBookingMaster.objects.filter(slot_booking_id=slot_booking_id).first()
        if not booking:
            return Response({"Success": False, "Message": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)

        # Only assigned technician or admins can update GPS tracking
        if token_user_type not in admin_roles:
            if token_user_type != 'technician' or booking.service_provider_id != token_user_id:
                return Response({"Success": False, "Message": "Access denied. Only the assigned technician can update tracking."}, status=status.HTTP_403_FORBIDDEN)

        # Check if booking is already Completed. If completed, lock and reject updates permanently.
        if str(booking.status or '').strip().lower() == 'completed':
            return Response({
                "Success": False,
                "Message": "Tracking is stopped for this case because it is already marked as Completed.",
                "is_completed": True
            }, status=status.HTTP_400_BAD_REQUEST)

        # Technician pushes location
        post_data = request.data.copy()
        post_data['user'] = token_user_id
        serializer = UserLocationHistorySerializer(data=post_data)
        if serializer.is_valid():
            serializer.save(legacy_location_id=request.data.get('legacy_location_id', 0))
            return Response({"Success": True, "Message": "Location saved"}, status=status.HTTP_201_CREATED)
        return Response({"Success": False, "Message": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

    elif request.method == 'GET':
        # Fetch locations for a booking
        booking_id = request.query_params.get('booking_id')
        if not booking_id:
            return Response({"Success": False, "Message": "booking_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        booking = SlotBookingMaster.objects.filter(slot_booking_id=booking_id).first()
        if not booking:
            return Response({"Success": False, "Message": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)

        # Enforce booking visibility authorization (prevents tracking IDOR across patients/technicians)
        if token_user_type in admin_roles:
            pass
        elif token_user_type == 'technician':
            if booking.service_provider_id != token_user_id:
                return Response({"Success": False, "Message": "Access denied to unassigned booking tracking."}, status=status.HTTP_403_FORBIDDEN)
        elif token_user_type in ['patient', 'partner']:
            if booking.user_id != token_user_id and (not booking.patient or booking.patient.user_id != token_user_id):
                return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        else:
            return Response({"Success": False, "Message": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        is_completed = (str(booking.status or '').strip().lower() == 'completed')
        booking_status = booking.status if booking.status else 'Pending'

        locations = UserLocationHistory.objects.filter(slot_booking_id=booking_id).order_by('timestamp')
        serializer = UserLocationHistorySerializer(locations, many=True)
        return Response({
            "Success": True, 
            "Markers": serializer.data,
            "is_completed": is_completed,
            "status": booking_status
        }, status=status.HTTP_200_OK)

@api_view(['POST'])
@throttle_classes([OTPRateThrottle])
@permission_classes([AllowAny])
def send_login_otp(request):
    mobile_or_username = request.data.get('mobile')
    if not mobile_or_username:
        return Response({"StatusCode": False, "Message": "Mobile number or username required"}, status=status.HTTP_400_BAD_REQUEST)
    
    from django.db import models
    user = User.objects.filter(models.Q(mobile_number=mobile_or_username) | models.Q(user_name=mobile_or_username)).first()
    
    if not user:
        return Response({"StatusCode": False, "Message": "User does not exist."}, status=status.HTTP_200_OK)
    
    actual_mobile = user.mobile_number
    if not actual_mobile:
        return Response({"StatusCode": False, "Message": "No mobile number attached to this user."}, status=status.HTTP_200_OK)

    otp_val = str(random.randint(100000, 999999))
    try:
        OtpMaster.objects.create(otp=otp_val, mobile=actual_mobile, otp_datetime=timezone.now())
        
        # Send SMS via Fast2SMS asynchronously
        url = "https://www.fast2sms.com/dev/bulkV2"
        headers = {
            "authorization": settings.FAST2SMS_API_KEY,
            "Content-Type": "application/json"
        }
        payload = {
            "route": "dlt",
            "sender_id": "XRAIHD",
            "message": "204048",
            "variables_values": otp_val,
            "numbers": actual_mobile
        }
        threading.Thread(target=send_sms_background, args=(url, headers, payload)).start()
        
        # Secure response: Do not leak unmasked actual_mobile in response
        masked_hint = f" ending in {actual_mobile[-4:]}" if len(actual_mobile) >= 4 else ""
        return Response({"StatusCode": True, "Message": f"OTP has been sent to your registered mobile number{masked_hint}."}, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({"StatusCode": False, "Message": "Unable to send OTP."}, status=status.HTTP_200_OK)

@api_view(['POST'])
@throttle_classes([AuthRateThrottle])
@permission_classes([AllowAny])
def login_with_otp(request):
    mobile = str(request.data.get('mobile') or '').strip()
    otp = str(request.data.get('otp') or '').strip()

    if not mobile or not otp:
        return Response({"Success": False, "message": "Mobile number and OTP are required."}, status=status.HTTP_200_OK)

    from django.db import models
    user = User.objects.filter(models.Q(mobile_number=mobile) | models.Q(user_name=mobile)).first()
    lookup_mobile = user.mobile_number if (user and user.mobile_number) else mobile

    if _is_otp_locked(lookup_mobile):
        return Response({"Success": False, "message": "Too many failed OTP attempts. Please wait 15 minutes before trying again."}, status=status.HTTP_429_TOO_MANY_REQUESTS)

    fifteen_minutes_ago = timezone.now() - datetime.timedelta(minutes=15)
    latest_otp = OtpMaster.objects.filter(
        mobile=lookup_mobile,
        otp_datetime__gte=fifteen_minutes_ago
    ).order_by('-otp_id').first()

    if latest_otp and str(latest_otp.otp).strip() == otp:
        # Invalidate OTP immediately to prevent replay attacks and clear lockouts
        OtpMaster.objects.filter(mobile=lookup_mobile).delete()
        _clear_otp_failures(lookup_mobile)

        if user:
            if not user.is_active:
                return Response({"Success": False, "message": "This account is inactive. Please contact administrator."}, status=status.HTTP_403_FORBIDDEN)

            try:
                from patients.sync import sync_patient_records_for_user
                sync_patient_records_for_user(user)
            except Exception as sync_err:
                print(f"Error syncing patient records on OTP login: {sync_err}")

            auth_data = _build_auth_payload(user)
            return Response({
                "Success": True,
                "message": "User has been logged in successfully.",
                **auth_data,
            }, status=status.HTTP_200_OK)
        else:
            return Response({"Success": False, "message": "User not found."}, status=status.HTTP_200_OK)

    _record_otp_failure(lookup_mobile)
    return Response({"Success": False, "message": "Invalid or expired OTP."}, status=status.HTTP_200_OK)


class DPDPConsentLogViewSet(viewsets.ModelViewSet):
    queryset = DPDPConsentLog.objects.all().order_by('-created_at')
    serializer_class = DPDPConsentLogSerializer
    pagination_class = StandardResultsSetPagination
    filter_backends = [filters.SearchFilter]
    search_fields = ['consent_id', 'patient_number', 'patient_id', 'full_name', 'email', 'shared_otp', 'status', 'notice_version']

    def get_queryset(self):
        user_info = getattr(self.request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        logged_in_user_id = user_info.get('UserID')

        queryset = DPDPConsentLog.objects.all().order_by('-created_at')

        # VAPT-04: Derive access strictly from authenticated session
        if u_type in ['admin', 'superadmin']:
            pass # SuperAdmin and Admin have complete directory visibility
        elif logged_in_user_id:
            # Patients/users can strictly view only their own DPDP consent log
            queryset = queryset.filter(user_id=logged_in_user_id)
        else:
            # Anonymous callers have zero access to consent logs
            return queryset.none()

        status_param = self.request.query_params.get('status')
        if status_param:
            queryset = queryset.filter(status=status_param.upper())
        patient_param = self.request.query_params.get('patient_number')
        if patient_param and u_type in ['admin', 'superadmin']:
            queryset = queryset.filter(patient_number=patient_param)
        patient_id_param = self.request.query_params.get('patient_id')
        if patient_id_param and u_type in ['admin', 'superadmin']:
            queryset = queryset.filter(patient_id=patient_id_param)
        consent_id_param = self.request.query_params.get('consent_id')
        if consent_id_param:
            queryset = queryset.filter(consent_id=consent_id_param)
        return queryset

    def perform_create(self, serializer):
        from rest_framework.exceptions import PermissionDenied
        user_info = getattr(self.request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        if u_type not in ['admin', 'superadmin']:
            raise PermissionDenied("Administrator privileges required to create consent logs directly.")
        serializer.save()

    def perform_update(self, serializer):
        from rest_framework.exceptions import PermissionDenied
        user_info = getattr(self.request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        if u_type not in ['admin', 'superadmin']:
            raise PermissionDenied("Administrator privileges required to modify consent logs directly.")
        serializer.save()

    def perform_destroy(self, instance):
        from rest_framework.exceptions import PermissionDenied
        user_info = getattr(self.request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        if u_type not in ['admin', 'superadmin']:
            raise PermissionDenied("Administrator privileges required to delete consent logs.")
        instance.delete()

    @action(detail=True, methods=['post'])
    def withdraw(self, request, pk=None):
        """Allows SuperAdmin to record consent withdrawal or approve a patient's pending revocation request"""
        user_info = getattr(request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        if u_type not in ['admin', 'superadmin']:
            return Response({"Success": False, "Message": "Access denied. Administrator privileges required to withdraw consent."}, status=status.HTTP_403_FORBIDDEN)

        consent = self.get_object()
        reason = request.data.get('reason', 'SuperAdmin recorded consent withdrawal under DPDP Act Section 6(4)')
        withdrawn_by = request.data.get('withdrawn_by', 'SuperAdmin')
        consent.status = 'WITHDRAWN'
        meta = consent.metadata or {}

        # Mark request as approved if pending
        if 'withdrawal_request' in meta:
            meta['withdrawal_request']['status'] = 'APPROVED'
            meta['withdrawal_request']['approved_at'] = timezone.now().isoformat()
            meta['withdrawal_request']['approved_by'] = withdrawn_by

        meta['withdrawal'] = {
            'withdrawn_at': timezone.now().isoformat(),
            'reason': reason,
            'withdrawn_by': withdrawn_by,
            'approved_from_request': bool(meta.get('withdrawal_request'))
        }
        consent.metadata = meta
        consent.save()
        return Response({"Success": True, "Message": "Consent revoked and status updated to WITHDRAWN successfully.", "status": consent.status})

    @action(detail=True, methods=['post'])
    def reject_withdrawal(self, request, pk=None):
        """Allows SuperAdmin to reject or dismiss a pending consent revocation request"""
        user_info = getattr(request, 'user_info', {})
        u_type = (user_info.get('UserType') or '').strip().lower()
        if u_type not in ['admin', 'superadmin']:
            return Response({"Success": False, "Message": "Access denied. Administrator privileges required to reject withdrawal."}, status=status.HTTP_403_FORBIDDEN)

        consent = self.get_object()
        remarks = request.data.get('remarks', 'Revocation request rejected/dismissed by SuperAdmin')
        rejected_by = request.data.get('rejected_by', 'SuperAdmin')
        consent.status = 'ACTIVE'
        meta = consent.metadata or {}
        if 'withdrawal_request' in meta:
            meta['withdrawal_request']['status'] = 'REJECTED'
            meta['withdrawal_request']['rejected_at'] = timezone.now().isoformat()
            meta['withdrawal_request']['rejected_by'] = rejected_by
            meta['withdrawal_request']['remarks'] = remarks
        consent.metadata = meta
        consent.save()
        return Response({"Success": True, "Message": "Revocation request rejected. Consent remains ACTIVE.", "status": consent.status})

    @action(detail=False, methods=['get', 'post', 'patch'], url_path='my-consent')
    def my_consent(self, request):
        """Allows logged-in patient to view their DPDP consent record, update granular preferences, or submit a revocation request."""
        user_info = getattr(request, 'user_info', {})
        user_id = user_info.get('UserID')
        if not user_id:
            return Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

        user = User.objects.filter(id=user_id).first()

        consent = None
        if user:
            # 1. Search by patient_id
            consent = DPDPConsentLog.objects.filter(patient_id=user.id).order_by('-created_at').first()
            # 2. If not found, search by patient_number
            if not consent and user.mobile_number:
                consent = DPDPConsentLog.objects.filter(patient_number=user.mobile_number).order_by('-created_at').first()
            # 3. If not found, search by user ForeignKey
            if not consent:
                consent = DPDPConsentLog.objects.filter(user=user).order_by('-created_at').first()

        if request.method == 'GET':
            if not consent:
                return Response({
                    "Success": False,
                    "Message": "No DPDP consent record found for this patient account.",
                    "consent": None
                }, status=status.HTTP_200_OK)
            serializer = self.get_serializer(consent)
            return Response({
                "Success": True,
                "consent": serializer.data
            }, status=status.HTTP_200_OK)

        elif request.method in ['POST', 'PATCH']:
            action_type = request.data.get('action', 'update_preferences')

            if not consent:
                return Response({
                    "Success": False,
                    "Message": "No active consent record found to update."
                }, status=status.HTTP_404_NOT_FOUND)

            # Patient triggers a withdrawal request -> DOES NOT directly revoke. Sets PENDING_WITHDRAWAL for SuperAdmin approval!
            if action_type in ['withdraw', 'request_withdrawal']:
                reason = request.data.get('reason', 'Patient requested consent revocation via Privacy Hub')
                consent.status = 'PENDING_WITHDRAWAL'
                meta = consent.metadata or {}
                meta['withdrawal_request'] = {
                    'requested_at': timezone.now().isoformat(),
                    'reason': reason,
                    'patient_id': user.id if user else None,
                    'patient_name': user.full_name or user.user_name if user else None,
                    'patient_mobile': user.mobile_number if user else consent.patient_number,
                    'status': 'PENDING'
                }
                consent.metadata = meta
                consent.save()
                serializer = self.get_serializer(consent)
                return Response({
                    "Success": True,
                    "Message": "Your consent revocation request has been submitted. It is now pending review and approval by the SuperAdmin / Data Protection Officer.",
                    "consent": serializer.data
                }, status=status.HTTP_200_OK)

            elif action_type == 'cancel_withdrawal_request':
                if consent.status == 'PENDING_WITHDRAWAL':
                    consent.status = 'ACTIVE'
                    meta = consent.metadata or {}
                    if 'withdrawal_request' in meta:
                        meta['withdrawal_request']['status'] = 'CANCELLED'
                        meta['withdrawal_request']['cancelled_at'] = timezone.now().isoformat()
                    consent.metadata = meta
                    consent.save()
                serializer = self.get_serializer(consent)
                return Response({
                    "Success": True,
                    "Message": "Revocation request cancelled. Your consent remains Active.",
                    "consent": serializer.data
                }, status=status.HTTP_200_OK)

            elif action_type == 'update_preferences':
                optional_prefs = request.data.get('optional_preferences', {})
                purposes = consent.consented_purposes or {}
                opt_dict = purposes.get('optional', {})

                # Update matching clauses in the optional dictionary
                for clause_key in list(opt_dict.keys()):
                    key_lower = clause_key.lower()
                    if 'research' in key_lower and 'research' in optional_prefs:
                        opt_dict[clause_key] = bool(optional_prefs['research'])
                    elif ('offer' in key_lower or 'marketing' in key_lower) and 'marketing' in optional_prefs:
                        opt_dict[clause_key] = bool(optional_prefs['marketing'])
                    elif ('retention' in key_lower or 'period' in key_lower) and 'retention' in optional_prefs:
                        opt_dict[clause_key] = bool(optional_prefs['retention'])

                purposes['optional'] = opt_dict
                consent.consented_purposes = purposes

                # Append audit entry to metadata
                meta = consent.metadata or {}
                history = meta.get('preference_history', [])
                history.append({
                    'updated_at': timezone.now().isoformat(),
                    'updated_by': f"Patient ({user.full_name or user.user_name if user else 'Self'})",
                    'preferences': optional_prefs
                })
                meta['preference_history'] = history
                consent.metadata = meta
                consent.save()

                serializer = self.get_serializer(consent)
                return Response({
                    "Success": True,
                    "Message": "Privacy preferences updated successfully.",
                    "consent": serializer.data
                }, status=status.HTTP_200_OK)

            return Response({"Success": False, "Message": "Invalid action"}, status=status.HTTP_400_BAD_REQUEST)


@api_view(['GET', 'POST', 'PATCH'])
def consultant_exam_api(request):
    """
    Retrieves or saves the exam answers and progress for the authenticated Consultant.
    """
    user_info = getattr(request, 'user_info', {})
    u_type = (user_info.get('UserType') or '').strip().lower()
    user_id = user_info.get('UserID')

    if not user_id or u_type not in ['consultant', 'admin', 'superadmin', 'consultant admin', 'consultant_admin', 'consultantadmin']:
        return Response({
            "Success": False,
            "Message": "Consultant user authentication required."
        }, status=status.HTTP_401_UNAUTHORIZED if not user_id else status.HTTP_403_FORBIDDEN)

    user = User.objects.filter(id=user_id).first()

    if not user:
        return Response({
            "Success": False,
            "Message": "Consultant user authentication required."
        }, status=status.HTTP_401_UNAUTHORIZED)

    exam_response = ConsultantExamResponse.objects.filter(user=user).order_by('-last_saved_at').first()
    if not exam_response:
        exam_response = ConsultantExamResponse.objects.create(
            user=user,
            exam_title='Primary Care Clinical Examination Module',
            answers={},
            current_view='intro',
            status='DRAFT',
            progress_stats={},
        )

    if request.method == 'GET':
        return Response({
            "Success": True,
            "exam_id": exam_response.id,
            "consultant": {
                "id": user.id,
                "user_name": user.user_name,
                "full_name": user.full_name or user.user_name,
                "email": user.email,
                "mobile": user.mobile_number,
            },
            "answers": exam_response.answers or {},
            "current_view": exam_response.current_view or 'intro',
            "status": exam_response.status,
            "progress_stats": exam_response.progress_stats or {},
            "compiled_summary": exam_response.compiled_summary,
            "last_saved_at": exam_response.last_saved_at.isoformat() if exam_response.last_saved_at else None,
            "submitted_at": exam_response.submitted_at.isoformat() if exam_response.submitted_at else None,
        }, status=status.HTTP_200_OK)

    elif request.method in ['POST', 'PATCH']:
        answers_data = request.data.get('answers')
        current_view = request.data.get('current_view')
        progress_stats = request.data.get('progress_stats')
        compiled_summary = request.data.get('compiled_summary')
        action = request.data.get('action')  # 'save' or 'submit'

        if answers_data is not None:
            exam_response.answers = answers_data
        if current_view is not None:
            exam_response.current_view = str(current_view)
        if progress_stats is not None:
            exam_response.progress_stats = progress_stats
        if compiled_summary is not None:
            exam_response.compiled_summary = compiled_summary

        if action == 'submit':
            exam_response.status = 'SUBMITTED'
            exam_response.submitted_at = timezone.now()

        exam_response.save()

        return Response({
            "Success": True,
            "Message": "Exam packet submitted successfully." if action == 'submit' else "Exam answers saved successfully.",
            "exam_id": exam_response.id,
            "status": exam_response.status,
            "last_saved_at": exam_response.last_saved_at.isoformat() if exam_response.last_saved_at else None,
            "submitted_at": exam_response.submitted_at.isoformat() if exam_response.submitted_at else None,
        }, status=status.HTTP_200_OK)


@api_view(['POST'])
def consultant_exam_submit(request):
    """
    Explicit submit endpoint for finalizing consultant exam submission.
    """
    user_info = getattr(request, 'user_info', {})
    u_type = (user_info.get('UserType') or '').strip().lower()
    user_id = user_info.get('UserID')

    if not user_id or u_type not in ['consultant', 'admin', 'superadmin', 'consultant admin', 'consultant_admin', 'consultantadmin']:
        return Response({
            "Success": False,
            "Message": "Consultant user authentication required."
        }, status=status.HTTP_401_UNAUTHORIZED if not user_id else status.HTTP_403_FORBIDDEN)

    user = User.objects.filter(id=user_id).first()

    if not user:
        return Response({
            "Success": False,
            "Message": "Consultant user authentication required."
        }, status=status.HTTP_401_UNAUTHORIZED)

    exam_response = ConsultantExamResponse.objects.filter(user=user).order_by('-last_saved_at').first()
    if not exam_response:
        exam_response = ConsultantExamResponse.objects.create(user=user)

    answers_data = request.data.get('answers')
    if answers_data is not None:
        exam_response.answers = answers_data
    compiled_summary = request.data.get('compiled_summary')
    if compiled_summary is not None:
        exam_response.compiled_summary = compiled_summary
    progress_stats = request.data.get('progress_stats')
    if progress_stats is not None:
        exam_response.progress_stats = progress_stats

    exam_response.status = 'SUBMITTED'
    exam_response.submitted_at = timezone.now()
    exam_response.save()

    return Response({
        "Success": True,
        "Message": "Exam packet submitted successfully.",
        "exam_id": exam_response.id,
        "status": exam_response.status,
        "submitted_at": exam_response.submitted_at.isoformat(),
    }, status=status.HTTP_200_OK)


def _check_consultant_admin(request):
    user_info = getattr(request, 'user_info', {})
    u_type = (user_info.get('UserType') or '').strip().lower()
    user_id = user_info.get('UserID')
    if not user_id:
        return Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)
    if u_type not in ['consultant admin', 'consultant_admin', 'consultantadmin', 'admin', 'superadmin']:
        return Response({"Success": False, "Message": "Consultant Admin privileges required."}, status=status.HTTP_403_FORBIDDEN)
    return None

def _sanitize_csv_cell(val):
    if val is None:
        return ''
    s = str(val)
    if s and s[0] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + s
    return s

@api_view(['GET'])
def consultant_submissions_list(request):
    """
    List all consultant examination submissions with filtering, search, and activity metrics.
    """
    auth_err = _check_consultant_admin(request)
    if auth_err:
        return auth_err

    qs = ConsultantExamResponse.objects.select_related('user', 'evaluated_by').all()

    # Search filter
    search_q = request.query_params.get('search', '').strip()
    if search_q:
        qs = qs.filter(
            Q(user__user_name__icontains=search_q) |
            Q(user__full_name__icontains=search_q) |
            Q(user__mobile_number__icontains=search_q) |
            Q(admin_notes__icontains=search_q)
        )

    # Status filter
    status_filter = request.query_params.get('status', '').strip().upper()
    if status_filter and status_filter != 'ALL':
        qs = qs.filter(status=status_filter)

    # Ordering
    order_by = request.query_params.get('ordering', '-last_saved_at')
    valid_orders = ['-last_saved_at', 'last_saved_at', '-submitted_at', 'submitted_at', '-started_at', 'started_at', 'status', '-status']
    if order_by in valid_orders:
        qs = qs.order_by(order_by)
    else:
        qs = qs.order_by('-last_saved_at')

    # Metrics computation across all consultant exams
    all_responses = ConsultantExamResponse.objects.all()
    total_consultants = User.objects.filter(user_type__user_type_name='Consultant').count()
    total_submissions = all_responses.count()
    submitted_count = all_responses.filter(status='SUBMITTED').count()
    draft_count = all_responses.filter(status='DRAFT').count()
    evaluated_count = all_responses.filter(status__in=['EVALUATED', 'APPROVED']).count()

    total_coverage = 0
    covered_items = 0
    for r in all_responses:
        stats = r.progress_stats or {}
        pct = stats.get('percent', 0)
        total_coverage += pct
        covered_items += 1
    avg_coverage = round(total_coverage / covered_items, 1) if covered_items > 0 else 0

    results = []
    for s in qs:
        stats = s.progress_stats or {}
        results.append({
            "id": s.id,
            "user_id": s.user.id if s.user else None,
            "username": s.user.user_name if s.user else 'Unknown',
            "full_name": s.user.full_name or (s.user.user_name if s.user else ''),
            "mobile_number": s.user.mobile_number if s.user else '',
            "status": s.status,
            "current_view": s.current_view,
            "progress_stats": stats,
            "completed_cases": stats.get('completed_cases', 0),
            "total_cases": stats.get('total_cases', 13),
            "percent": stats.get('percent', 0),
            "answered_count": len(s.answers.keys()) if isinstance(s.answers, dict) else 0,
            "admin_notes": s.admin_notes or '',
            "evaluated_at": s.evaluated_at.isoformat() if s.evaluated_at else None,
            "evaluated_by_name": s.evaluated_by.full_name or s.evaluated_by.user_name if s.evaluated_by else None,
            "started_at": s.started_at.isoformat() if s.started_at else None,
            "last_saved_at": s.last_saved_at.isoformat() if s.last_saved_at else None,
            "submitted_at": s.submitted_at.isoformat() if s.submitted_at else None,
        })

    return Response({
        "Success": True,
        "Metrics": {
            "total_consultants": total_consultants,
            "total_submissions": total_submissions,
            "submitted_count": submitted_count,
            "draft_count": draft_count,
            "evaluated_count": evaluated_count,
            "avg_coverage": avg_coverage,
        },
        "Total": len(results),
        "Submissions": results
    }, status=status.HTTP_200_OK)


@api_view(['GET', 'PATCH', 'DELETE'])
def consultant_submission_detail(request, id):
    """
    Retrieve full details, update evaluation status / notes, or delete a consultant submission.
    """
    auth_err = _check_consultant_admin(request)
    if auth_err:
        return auth_err

    submission = ConsultantExamResponse.objects.select_related('user', 'evaluated_by').filter(id=id).first()
    if not submission:
        return Response({"Success": False, "Message": "Consultant submission not found."}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        return Response({
            "Success": True,
            "submission": {
                "id": submission.id,
                "user_id": submission.user.id if submission.user else None,
                "username": submission.user.user_name if submission.user else 'Unknown',
                "full_name": submission.user.full_name or (submission.user.user_name if submission.user else ''),
                "mobile_number": submission.user.mobile_number if submission.user else '',
                "email": submission.user.email if submission.user else '',
                "exam_title": submission.exam_title,
                "status": submission.status,
                "current_view": submission.current_view,
                "progress_stats": submission.progress_stats or {},
                "answers": submission.answers or {},
                "compiled_summary": submission.compiled_summary or '',
                "admin_notes": submission.admin_notes or '',
                "evaluated_at": submission.evaluated_at.isoformat() if submission.evaluated_at else None,
                "evaluated_by_name": submission.evaluated_by.full_name or submission.evaluated_by.user_name if submission.evaluated_by else None,
                "started_at": submission.started_at.isoformat() if submission.started_at else None,
                "last_saved_at": submission.last_saved_at.isoformat() if submission.last_saved_at else None,
                "submitted_at": submission.submitted_at.isoformat() if submission.submitted_at else None,
            }
        }, status=status.HTTP_200_OK)

    elif request.method == 'PATCH':
        new_status = request.data.get('status')
        admin_notes = request.data.get('admin_notes')

        if new_status and new_status in dict(ConsultantExamResponse.STATUS_CHOICES):
            submission.status = new_status
            if new_status in ['EVALUATED', 'APPROVED']:
                submission.evaluated_at = timezone.now()
                user_info = getattr(request, 'user_info', {})
                eval_user_id = user_info.get('UserID')
                if eval_user_id:
                    submission.evaluated_by = User.objects.filter(id=eval_user_id).first()
            elif new_status == 'DRAFT':
                submission.submitted_at = None

        if admin_notes is not None:
            submission.admin_notes = admin_notes

        submission.save()

        return Response({
            "Success": True,
            "Message": "Submission updated successfully.",
            "status": submission.status,
            "admin_notes": submission.admin_notes,
            "evaluated_at": submission.evaluated_at.isoformat() if submission.evaluated_at else None,
        }, status=status.HTTP_200_OK)

    elif request.method == 'DELETE':
        submission.delete()
        return Response({"Success": True, "Message": "Consultant submission deleted successfully."}, status=status.HTTP_200_OK)


@api_view(['GET'])
def consultant_submission_download(request, id):
    """
    Download a single consultant submission as a formatted text file.
    """
    auth_err = _check_consultant_admin(request)
    if auth_err:
        return auth_err

    submission = ConsultantExamResponse.objects.select_related('user').filter(id=id).first()
    if not submission:
        return Response({"Success": False, "Message": "Consultant submission not found."}, status=status.HTTP_404_NOT_FOUND)

    doc_name = (submission.user.full_name or submission.user.user_name or "Consultant").replace(' ', '_')
    summary_text = submission.compiled_summary
    if not summary_text:
        summary_text = f"Consultant: Dr. {doc_name}\nStatus: {submission.status}\nLast Saved: {submission.last_saved_at}\n\n(No compiled summary text available.)"

    response = HttpResponse(summary_text, content_type='text/plain; charset=utf-8')
    filename = f"Consultant_Evaluation_{doc_name}_{submission.last_saved_at.strftime('%Y%m%d') if submission.last_saved_at else 'report'}.txt"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@api_view(['GET'])
def consultant_submissions_export_csv(request):
    """
    Export all consultant submissions to CSV format for download.
    """
    auth_err = _check_consultant_admin(request)
    if auth_err:
        return auth_err

    submissions = ConsultantExamResponse.objects.select_related('user', 'evaluated_by').all().order_by('-last_saved_at')

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="Consultant_Evaluations_Summary_{timezone.now().strftime("%Y%m%d_%H%M")}.csv"'

    writer = csv.writer(response)
    writer.writerow([
        "Submission ID",
        "Username",
        "Doctor Full Name",
        "Mobile Number",
        "Status",
        "Completed Cases",
        "Total Cases",
        "Coverage (%)",
        "Current Tab",
        "Started At",
        "Last Saved At",
        "Submitted At",
        "Evaluated At",
        "Evaluated By",
        "Admin Notes"
    ])

    for s in submissions:
        stats = s.progress_stats or {}
        writer.writerow([
            s.id,
            _sanitize_csv_cell(s.user.user_name if s.user else ''),
            _sanitize_csv_cell(s.user.full_name if s.user else ''),
            _sanitize_csv_cell(s.user.mobile_number if s.user else ''),
            s.status,
            stats.get('completed_cases', 0),
            stats.get('total_cases', 13),
            f"{stats.get('percent', 0)}%",
            _sanitize_csv_cell(s.current_view),
            s.started_at.strftime('%Y-%m-%d %H:%M:%S') if s.started_at else '',
            s.last_saved_at.strftime('%Y-%m-%d %H:%M:%S') if s.last_saved_at else '',
            s.submitted_at.strftime('%Y-%m-%d %H:%M:%S') if s.submitted_at else '',
            s.evaluated_at.strftime('%Y-%m-%d %H:%M:%S') if s.evaluated_at else '',
            _sanitize_csv_cell(s.evaluated_by.full_name or s.evaluated_by.user_name if s.evaluated_by else ''),
            _sanitize_csv_cell(s.admin_notes or '')
        ])

    return response






@api_view(['POST'])
@throttle_classes([OTPRateThrottle])
@permission_classes([AllowAny])
def submit_technician_onboarding(request):
    try:
        import json, os, uuid
        from django.utils.html import strip_tags

        data = request.data.copy()

        # Strip administrative fields so applicants cannot self-approve or tamper with rates
        for protected_field in ['status', 'agreed_rates', 'admin_notes', 'email_sent', 'email_sent_at', 'reviewed_at', 'reviewed_by']:
            data.pop(protected_field, None)

        full_name = strip_tags(str(data.get('full_name', '') or '')).strip()
        mobile_number = strip_tags(str(data.get('mobile_number', '') or '')).strip()
        address = strip_tags(str(data.get('address', '') or '')).strip()
        
        if not full_name or not mobile_number or not address:
            return Response({
                'Success': False,
                'Message': 'Full Name, Mobile Number, and Address are required.'
            }, status=status.HTTP_400_BAD_REQUEST)

        # Sanitize free-text fields
        data['full_name'] = full_name
        data['mobile_number'] = mobile_number
        data['address'] = address
        for text_key in ['city', 'state', 'work_location', 'education_qualification', 'experience_details', 'account_holder_name', 'bank_name', 'branch_name']:
            if text_key in data and isinstance(data[text_key], str):
                data[text_key] = strip_tags(data[text_key]).strip()

        # Validate uploaded photos (only safe image formats <= 10MB, randomized filenames)
        for img_field in ['photo', 'live_photo']:
            img_file = request.FILES.get(img_field)
            if img_file:
                err_msg = _validate_and_rename_image_file(img_file, img_field)
                if err_msg:
                    return Response({'Success': False, 'Message': err_msg}, status=status.HTTP_400_BAD_REQUEST)

        skills_raw = data.get('skills')
        if skills_raw:
            if isinstance(skills_raw, str):
                try:
                    parsed_skills = json.loads(skills_raw)
                    if isinstance(parsed_skills, list):
                        data['skills'] = json.dumps([strip_tags(str(s)).strip() for s in parsed_skills])
                except Exception:
                    items = [strip_tags(s).strip() for s in skills_raw.split(',') if s.strip()]
                    data['skills'] = json.dumps(items)
            elif isinstance(skills_raw, list):
                data['skills'] = json.dumps([strip_tags(str(s)).strip() for s in skills_raw])

        serializer = TechnicianOnboardingSerializer(data=data)
        if serializer.is_valid():
            onboarding = serializer.save(status='PENDING')
            return Response({
                'Success': True,
                'Message': 'Application submitted successfully! Our team will review your application shortly.',
                'id': onboarding.id,
                'status': onboarding.status
            }, status=status.HTTP_201_CREATED)
        else:
            return Response({
                'Success': False,
                'Message': 'Validation failed',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

    except Exception as e:
        return Response({
            'Success': False,
            'Message': "Submission error occurred."
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


def send_technician_confirmation_email(app, agreed_rates=None, custom_message=None):
    if not app.email:
        raise ValueError("Technician does not have an email address provided.")
    
    import json
    from django.utils.html import escape
    rates_raw = agreed_rates or app.agreed_rates
    rates_list = []
    rates_is_tabular = False

    if rates_raw:
        if isinstance(rates_raw, list):
            rates_list = rates_raw
            rates_is_tabular = True
        elif isinstance(rates_raw, str):
            try:
                parsed = json.loads(rates_raw)
                if isinstance(parsed, list):
                    rates_list = parsed
                    rates_is_tabular = True
            except Exception:
                pass

    if rates_is_tabular and rates_list:
        rates_rows_html = "".join([
            f"""
            <tr style="border-bottom: 1px solid #e2e8f0; font-size: 13px;">
              <td style="padding: 10px 12px; font-weight: 600; color: #0f172a;">{escape(str(r.get('service', 'Service')))}</td>
              <td style="padding: 10px 12px; font-weight: 800; color: #0f766e;">₹{escape(str(r.get('rate', '0')))}</td>
              <td style="padding: 10px 12px; color: #475569; font-size: 12px;">{escape(str(r.get('unit', 'Per Case')))}</td>
              <td style="padding: 10px 12px; color: #64748b; font-size: 12px;">{escape(str(r.get('notes', '')))}</td>
            </tr>
            """
            for r in rates_list
        ])
        rates_html_block = f"""
        <table style="width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; background: #ffffff; border-radius: 8px; overflow: hidden; border: 1px solid #ccfbf1;">
          <thead>
            <tr style="background: #0f766e; color: #ffffff; text-align: left; font-size: 11px; text-transform: uppercase;">
              <th style="padding: 9px 12px;">Service / Modality</th>
              <th style="padding: 9px 12px;">Agreed Rate</th>
              <th style="padding: 9px 12px;">Billing Unit</th>
              <th style="padding: 9px 12px;">Remarks</th>
            </tr>
          </thead>
          <tbody>
            {rates_rows_html}
          </tbody>
        </table>
        """
        rates_plain_text = "\n".join([
            f"  - {r.get('service')}: ₹{r.get('rate')} ({r.get('unit')}) {('(' + r.get('notes') + ')') if r.get('notes') else ''}"
            for r in rates_list
        ])
    else:
        rates_display_text = str(rates_raw or "Standard rates as discussed with operations team")
        rates_html_block = f'<div style="font-size: 14px; font-weight: 700; color: #134e4a; white-space: pre-wrap;">{escape(rates_display_text)}</div>'
        rates_plain_text = rates_display_text

    skills_display = ", ".join(app.skills) if isinstance(app.skills, list) else str(app.skills or "Diagnostic Procedures")
    
    subject = "Welcome to XRAi Digital Field Network - Application Approved!"
    from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'info@xraidigital.com')
    to_email = [app.email]

    safe_name = escape(str(app.full_name or ''))
    safe_custom_message = escape(str(custom_message or '')) if custom_message else ''
    safe_skills = escape(skills_display)
    safe_location = escape(str(app.work_location or ''))
    safe_mobile = escape(str(app.mobile_number or ''))
    safe_bank = escape(str(app.bank_name or 'On file'))

    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <meta charset="utf-8">
      <style>
        body {{ font-family: 'Segoe UI', Arial, sans-serif; line-height: 1.6; color: #333333; margin: 0; padding: 0; background-color: #f4f6f9; }}
        .container {{ max-width: 600px; margin: 20px auto; background: #ffffff; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 15px rgba(0,0,0,0.08); }}
        .header {{ background: linear-gradient(135deg, #172554, #008ba3); color: #ffffff; padding: 30px 25px; text-align: center; }}
        .header h1 {{ margin: 0 0 8px 0; font-size: 24px; font-weight: 800; letter-spacing: -0.5px; }}
        .header p {{ margin: 0; font-size: 14px; color: #e0f2fe; }}
        .body-content {{ padding: 30px 25px; }}
        .badge-success {{ display: inline-block; background-color: #dcfce7; color: #166534; font-weight: bold; font-size: 12px; padding: 4px 12px; border-radius: 50px; text-transform: uppercase; margin-bottom: 15px; }}
        .rates-card {{ background-color: #f0fdfa; border: 2px dashed #00acc1; border-radius: 10px; padding: 18px; margin: 20px 0; }}
        .rates-card h3 {{ margin: 0 0 10px 0; color: #0f766e; font-size: 16px; font-weight: bold; }}
        .details-table {{ width: 100%; border-collapse: collapse; margin: 20px 0; }}
        .details-table td {{ padding: 8px 12px; border-bottom: 1px solid #f1f5f9; font-size: 13px; }}
        .details-table td.label {{ color: #64748b; font-weight: 600; width: 38%; }}
        .details-table td.value {{ color: #0f172a; font-weight: 600; }}
        .steps {{ background: #f8fafc; border-radius: 10px; padding: 18px; margin: 20px 0; }}
        .steps h4 {{ margin: 0 0 10px 0; color: #1e293b; font-size: 14px; font-weight: bold; }}
        .steps ol {{ margin: 0; padding-left: 20px; font-size: 13px; color: #475569; }}
        .steps li {{ margin-bottom: 8px; }}
        .footer {{ background: #f1f5f9; padding: 20px; text-align: center; font-size: 12px; color: #64748b; border-top: 1px solid #e2e8f0; }}
      </style>
    </head>
    <body>
      <div class="container">
        <div class="header">
          <h1>XRAi Digital Field Network</h1>
          <p>Care at Home Diagnostic Services</p>
        </div>
        <div class="body-content">
          <span class="badge-success">&#10003; Application Approved</span>
          <h2 style="margin: 0 0 12px 0; color: #0f172a; font-size: 20px;">Dear {safe_name},</h2>
          <p style="font-size: 14px; color: #334155; margin-bottom: 16px;">
            We are pleased to inform you that your onboarding application to join <strong>XRAi Digital</strong> as a Field Diagnostic Technician has been <strong>approved</strong>!
          </p>
          
          {f'<div style="background-color: #f8fafc; border-left: 4px solid #0284c7; padding: 12px 16px; margin: 16px 0; font-size: 13px; color: #0369a1;">{safe_custom_message}</div>' if safe_custom_message else ''}

          <div class="rates-card">
            <h3>Agreed Technician Payout Rates:</h3>
            {rates_html_block}
          </div>

          <table class="details-table">
            <tr>
              <td class="label">Approved Modalities:</td>
              <td class="value">{safe_skills}</td>
            </tr>
            <tr>
              <td class="label">Operating Location:</td>
              <td class="value">{safe_location}</td>
            </tr>
            <tr>
              <td class="label">Contact Mobile:</td>
              <td class="value">{safe_mobile}</td>
            </tr>
            <tr>
              <td class="label">Registered Bank:</td>
              <td class="value">{safe_bank}</td>
            </tr>
          </table>

          <div class="steps">
            <h4>Next Steps for Field Deployment:</h4>
            <ol>
              <li>Our Field Operations Coordinator will connect with you on <strong>{safe_mobile}</strong> to coordinate kit verification and route assignments.</li>
              <li>You will receive your <strong>Technician Mobile App credentials</strong> to start receiving home-visit diagnostic bookings.</li>
              <li>All completed cases will be logged on your app and payouts will be credited per the agreed rates above.</li>
            </ol>
          </div>

          <p style="font-size: 13px; color: #475569; margin-top: 24px;">
            If you have any questions or require support, please contact operations at <a href="mailto:info@xraidigital.com" style="color: #00acc1; font-weight: 600;">info@xraidigital.com</a> or Toll-Free <strong>1800 270 2900</strong>.
          </p>
        </div>
        <div class="footer">
          <p style="margin: 0 0 4px 0;"><strong>XRAi Digital</strong> &bull; A Unit of U4RAD Technologies Pvt Ltd</p>
          <p style="margin: 0;">CIN: U86100HR2024PTC120732 | Gurgaon & Kolkata, India</p>
        </div>
      </div>
    </body>
    </html>
    """

    plain_message = f"""Dear {app.full_name},

Congratulations! Your onboarding application to join XRAi Digital as a Field Diagnostic Technician has been APPROVED.

AGREED PAYOUT RATES:
{rates_plain_text}

Approved Modalities: {skills_display}
Operating Location: {app.work_location}
Contact Mobile: {app.mobile_number}
Registered Bank: {app.bank_name or 'On file'}

NEXT STEPS:
1. Our Field Operations Coordinator will connect with you on {app.mobile_number} to coordinate kit verification and route assignments.
2. You will receive your Technician Mobile App credentials to start receiving home-visit diagnostic bookings.
3. All completed cases will be logged on your app and payouts will be credited per the agreed rates above.

Best regards,
XRAi Digital Field Operations Team
A Unit of U4RAD Technologies Pvt Ltd
Email: info@xraidigital.com | Toll-Free: 1800 270 2900
"""

    msg = EmailMultiAlternatives(subject, plain_message, from_email, to_email)
    msg.attach_alternative(html_content, "text/html")
    msg.send(fail_silently=False)


@api_view(['GET', 'PATCH', 'POST'])
def admin_technician_onboardings(request):
    user_info = getattr(request, 'user_info', {})
    u_type = (user_info.get('UserType') or '').strip().lower()
    if u_type not in ['admin', 'superadmin', 'technician admin', 'technician_admin']:
        return Response({'Success': False, 'Message': 'Unauthorized. Administrator access required.'}, status=status.HTTP_403_FORBIDDEN)

    if request.method == 'GET':
        status_filter = request.query_params.get('status')
        search_query = request.query_params.get('search')
        
        qs = TechnicianOnboarding.objects.all().order_by('-created_at')
        if status_filter and status_filter.upper() != 'ALL':
            qs = qs.filter(status=status_filter.upper())
        if search_query:
            qs = qs.filter(
                Q(full_name__icontains=search_query) |
                Q(mobile_number__icontains=search_query) |
                Q(city__icontains=search_query) |
                Q(work_location__icontains=search_query) |
                Q(education_qualification__icontains=search_query)
            )
            
        stats = {
            'total_applications': TechnicianOnboarding.objects.count(),
            'pending_review': TechnicianOnboarding.objects.filter(status='PENDING').count(),
            'approved_working': TechnicianOnboarding.objects.filter(status='APPROVED').count(),
            'rejected': TechnicianOnboarding.objects.filter(status='REJECTED').count(),
        }
        
        serializer = TechnicianOnboardingSerializer(qs, many=True)
        return Response({
            'Success': True,
            'stats': stats,
            'applications': serializer.data
        }, status=status.HTTP_200_OK)

    elif request.method in ('PATCH', 'POST'):
        app_id = request.data.get('id')
        new_status = request.data.get('status')
        agreed_rates = request.data.get('agreed_rates')
        admin_notes = request.data.get('admin_notes')
        send_email = request.data.get('send_email', False)
        custom_message = request.data.get('custom_message')
        
        if not app_id:
            return Response({'Success': False, 'Message': 'Application id is required'}, status=status.HTTP_400_BAD_REQUEST)
            
        try:
            app = TechnicianOnboarding.objects.get(id=app_id)
            if new_status:
                app.status = new_status.upper()
            if agreed_rates is not None:
                if isinstance(agreed_rates, (list, dict)):
                    import json
                    app.agreed_rates = json.dumps(agreed_rates)
                else:
                    app.agreed_rates = str(agreed_rates).strip()
            if admin_notes is not None:
                app.admin_notes = admin_notes.strip()
            app.reviewed_at = timezone.now()

            email_sent = False
            email_error = None
            if send_email:
                if not app.email:
                    email_error = "Technician has no email address on file."
                else:
                    try:
                        send_technician_confirmation_email(app, agreed_rates=app.agreed_rates, custom_message=custom_message)
                        email_sent = True
                        app.email_sent = True
                        app.email_sent_at = timezone.now()
                    except Exception as em_err:
                        email_error = str(em_err)
                        print(f"Error sending technician approval email: {em_err}")

            app.save()

            msg = "Application updated successfully."
            if new_status:
                msg = f"Application marked as {new_status}."
            if email_sent:
                msg += f" Confirmation email sent to {app.email}."
            elif email_error:
                msg += f" (Note: Email could not be delivered: {email_error})"

            return Response({
                'Success': True,
                'Message': msg,
                'email_sent': email_sent,
                'email_error': email_error,
                'application': TechnicianOnboardingSerializer(app).data
            }, status=status.HTTP_200_OK)
        except TechnicianOnboarding.DoesNotExist:
            return Response({'Success': False, 'Message': 'Application not found'}, status=status.HTTP_404_NOT_FOUND)


PARTNER_BILLING_ADMIN_ROLES = {'admin', 'superadmin', 'accounts', 'accounts admin', 'accounts_admin', 'accountsadmin'}


class PartnerProfileViewSet(viewsets.ModelViewSet):
    """
    Manages Partner / Client billing profiles (Company Name, Billing Address, State, Encrypted PAN/GST, Payment Terms).
    Restricted strictly to Admin, SuperAdmin, and Accounts roles (Partners have read-only access to own profile).
    """
    queryset = PartnerProfile.objects.select_related('user').prefetch_related('service_rates').all().order_by('company_name')
    serializer_class = PartnerProfileSerializer
    pagination_class = StandardResultsSetPagination
    filter_backends = [filters.SearchFilter]
    search_fields = ['company_name', 'user__user_name', 'user__full_name', 'city', 'state_name', 'contact_person']

    def _get_role(self):
        user_info = getattr(self.request, 'user_info', {})
        return str(user_info.get('UserType', '')).strip().lower(), user_info.get('UserID')

    def get_queryset(self):
        u_type, logged_in_user_id = self._get_role()
        qs = PartnerProfile.objects.select_related('user').prefetch_related('service_rates').all().order_by('company_name')

        if not logged_in_user_id:
            return qs.none()

        if u_type in PARTNER_BILLING_ADMIN_ROLES:
            user_id_param = self.request.query_params.get('user_id')
            if user_id_param:
                qs = qs.filter(user_id=user_id_param)
            is_active_param = self.request.query_params.get('is_active')
            if is_active_param is not None and is_active_param != '':
                qs = qs.filter(is_active=str(is_active_param).lower() in ('true', '1'))
            return qs

        if u_type == 'partner':
            return qs.filter(user_id=logged_in_user_id)

        return qs.none()

    def _require_billing_admin(self):
        from rest_framework.exceptions import PermissionDenied
        u_type, logged_in_user_id = self._get_role()
        if not logged_in_user_id or u_type not in PARTNER_BILLING_ADMIN_ROLES:
            raise PermissionDenied("Administrator or Accounts privileges required to modify partner billing profiles.")

    def _sync_missing_partner_profiles(self):
        """Ensures every User with UserType='Partner' has an auto-linked PartnerProfile."""
        existing_user_ids = set(PartnerProfile.objects.values_list('user_id', flat=True))
        all_users = User.objects.select_related('user_type').filter(user_type__isnull=False)
        created_count = 0
        for u in all_users:
            role_name = (u.user_type.user_type_name or '').strip().lower()
            if role_name == 'partner' and u.id not in existing_user_ids:
                PartnerProfile.objects.get_or_create(
                    user=u,
                    defaults={
                        'company_name': (u.full_name or u.user_name or f'Partner {u.id}').strip(),
                        'billing_address': '',
                        'state_name': '',
                        'contact_phone': u.mobile_number or '',
                        'billing_email': u.email or None,
                        'payment_terms': '15 Days',
                        'is_active': bool(u.is_active if u.is_active is not None else True),
                    }
                )
                existing_user_ids.add(u.id)
                created_count += 1
        return created_count

    def list(self, request, *args, **kwargs):
        u_type, logged_in_user_id = self._get_role()
        if logged_in_user_id and u_type in PARTNER_BILLING_ADMIN_ROLES:
            self._sync_missing_partner_profiles()
        return super().list(request, *args, **kwargs)

    @action(detail=False, methods=['post'], url_path='sync-partners')
    def sync_partners(self, request):
        self._require_billing_admin()
        created = self._sync_missing_partner_profiles()
        total = PartnerProfile.objects.filter(user__user_type__user_type_name__iexact='Partner').count()
        return Response({
            'Success': True,
            'created_count': created,
            'total_partners': total,
            'Message': f'Synced partners successfully ({created} newly added, {total} total).'
        }, status=status.HTTP_200_OK)

    def perform_create(self, serializer):
        self._require_billing_admin()
        serializer.save()

    def create(self, request, *args, **kwargs):
        self._require_billing_admin()
        user_id = request.data.get('user')
        if user_id:
            existing = PartnerProfile.objects.filter(user_id=user_id).first()
            if existing:
                serializer = self.get_serializer(existing, data=request.data, partial=True)
                serializer.is_valid(raise_exception=True)
                self.perform_update(serializer)
                return Response(serializer.data, status=status.HTTP_200_OK)
        return super().create(request, *args, **kwargs)

    def perform_update(self, serializer):
        self._require_billing_admin()
        serializer.save()

    def perform_destroy(self, instance):
        self._require_billing_admin()
        instance.delete()


def _require_operations_admin(request):
    """Restrict Contact Us inbox management strictly to Operations Admin / SuperAdmin."""
    user_info = getattr(request, 'user_info', {})
    u_type = str(user_info.get('UserType', '')).strip().lower()
    uid = user_info.get('UserID')
    if not uid:
        return None, Response({'Success': False, 'Message': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)
    if u_type not in ('admin', 'superadmin'):
        return None, Response({'Success': False, 'Message': 'Access denied. Operations Administrator privileges required.'}, status=status.HTTP_403_FORBIDDEN)
    return uid, None


@api_view(['POST'])
@throttle_classes([OTPRateThrottle])
@permission_classes([AllowAny])
def contact_us_submit(request):
    """Public endpoint to persist Contact Us submissions safely with XSS sanitization."""
    data = {
        'name': request.data.get('name', ''),
        'email': request.data.get('email', ''),
        'phone': request.data.get('phone', ''),
        'message': request.data.get('message', ''),
    }
    serializer = ContactInquirySerializer(data=data)
    if not serializer.is_valid():
        return Response({'Success': False, 'Message': 'Please check the highlighted fields.', 'Errors': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

    inquiry = serializer.save(status='NEW')
    return Response({
        'Success': True,
        'Message': 'Your message was successfully sent!',
        'id': inquiry.id,
    }, status=status.HTTP_201_CREATED)


@api_view(['GET'])
def admin_contact_inquiries_list(request):
    """List Contact Us inquiries for Operations Admin with search, status filter, and counts."""
    _, err_resp = _require_operations_admin(request)
    if err_resp:
        return err_resp

    qs = ContactInquiry.objects.select_related('handled_by').all().order_by('-created_at')
    counts = {
        'total': qs.count(),
        'new': qs.filter(status='NEW').count(),
        'in_progress': qs.filter(status='IN_PROGRESS').count(),
        'resolved': qs.filter(status='RESOLVED').count(),
    }

    status_filter = (request.query_params.get('status') or '').strip().upper()
    if status_filter and status_filter != 'ALL':
        qs = qs.filter(status=status_filter)

    search_q = (request.query_params.get('search') or '').strip()
    if search_q:
        qs = qs.filter(
            Q(name__icontains=search_q)
            | Q(email__icontains=search_q)
            | Q(phone__icontains=search_q)
            | Q(message__icontains=search_q)
        )

    paginator = StandardResultsSetPagination()
    paginated = paginator.paginate_queryset(qs, request)
    serializer = ContactInquirySerializer(paginated, many=True)
    resp = paginator.get_paginated_response(serializer.data)
    resp.data['counts'] = counts
    return resp


@api_view(['PATCH', 'DELETE'])
def admin_contact_inquiry_detail(request, id):
    """Update status/notes on a Contact Us inquiry or remove it from the Operations inbox."""
    admin_uid, err_resp = _require_operations_admin(request)
    if err_resp:
        return err_resp

    try:
        inquiry = ContactInquiry.objects.get(id=id)
    except ContactInquiry.DoesNotExist:
        return Response({'Success': False, 'Message': 'Contact inquiry not found.'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'DELETE':
        inquiry.delete()
        return Response({'Success': True, 'Message': 'Inquiry deleted.'}, status=status.HTTP_200_OK)

    allowed_statuses = {'NEW', 'IN_PROGRESS', 'RESOLVED'}
    patch_data = {}
    if 'status' in request.data:
        new_status = str(request.data.get('status') or '').strip().upper()
        if new_status not in allowed_statuses:
            return Response({'Success': False, 'Message': 'Invalid status. Expected NEW, IN_PROGRESS, or RESOLVED.'}, status=status.HTTP_400_BAD_REQUEST)
        patch_data['status'] = new_status
    if 'admin_notes' in request.data:
        patch_data['admin_notes'] = request.data.get('admin_notes') or ''

    serializer = ContactInquirySerializer(inquiry, data=patch_data, partial=True)
    if not serializer.is_valid():
        return Response({'Success': False, 'Message': 'Validation failed.', 'Errors': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

    updated = serializer.save(handled_by_id=admin_uid)
    return Response({'Success': True, 'Message': 'Inquiry updated successfully.', 'inquiry': ContactInquirySerializer(updated).data}, status=status.HTTP_200_OK)


    @action(detail=False, methods=['get'], url_path='available-partners')
    def available_partners(self, request):
        """
        Returns all User accounts with UserType='Partner' and shows whether each has a billing profile configured.
        """
        u_type, logged_in_user_id = self._get_role()
        if not logged_in_user_id or u_type not in PARTNER_BILLING_ADMIN_ROLES:
            return Response({"Success": False, "Message": "Access denied. Administrator or Accounts privileges required."}, status=status.HTTP_403_FORBIDDEN)

        partners = User.objects.select_related('user_type').filter(
            user_type__user_type_name__iexact='Partner'
        ).order_by('-id')
        existing_profiles = {
            pp.user_id: pp for pp in PartnerProfile.objects.all()
        }

        items = []
        for u in partners:
            pp = existing_profiles.get(u.id)
            items.append({
                'user_id': u.id,
                'user_name': u.user_name,
                'full_name': u.full_name or u.user_name,
                'mobile_number': u.mobile_number or '',
                'email': u.email or '',
                'is_active': u.is_active,
                'has_profile': pp is not None,
                'profile_id': pp.id if pp else None,
                'company_name': pp.company_name if pp else '',
                'state_name': pp.state_name if pp else '',
                'payment_terms': pp.payment_terms if pp else '15 Days',
            })

        return Response({'Success': True, 'partners': items}, status=status.HTTP_200_OK)


class PartnerServiceRateViewSet(viewsets.ModelViewSet):
    """
    Manages optional per-partner contracted rates (Option C pricing).
    """
    queryset = PartnerServiceRate.objects.select_related('partner_profile', 'service_group', 'service').all()
    serializer_class = PartnerServiceRateSerializer
    pagination_class = StandardResultsSetPagination

    def _get_role(self):
        user_info = getattr(self.request, 'user_info', {})
        return str(user_info.get('UserType', '')).strip().lower(), user_info.get('UserID')

    def get_queryset(self):
        u_type, logged_in_user_id = self._get_role()
        qs = PartnerServiceRate.objects.select_related('partner_profile', 'service_group', 'service').all()
        if not logged_in_user_id:
            return qs.none()
        if u_type in PARTNER_BILLING_ADMIN_ROLES:
            pp_id = self.request.query_params.get('partner_profile')
            if pp_id:
                qs = qs.filter(partner_profile_id=pp_id)
            return qs
        if u_type == 'partner':
            return qs.filter(partner_profile__user_id=logged_in_user_id)
        return qs.none()

    def _require_billing_admin(self):
        from rest_framework.exceptions import PermissionDenied
        u_type, logged_in_user_id = self._get_role()
        if not logged_in_user_id or u_type not in PARTNER_BILLING_ADMIN_ROLES:
            raise PermissionDenied("Administrator or Accounts privileges required to modify partner service rates.")

    def perform_create(self, serializer):
        self._require_billing_admin()
        serializer.save()

    def perform_update(self, serializer):
        self._require_billing_admin()
        serializer.save()

    def perform_destroy(self, instance):
        self._require_billing_admin()
        instance.delete()


def _require_operations_admin(request):
    """Restrict Contact Us inbox management strictly to Operations Admin / SuperAdmin."""
    user_info = getattr(request, 'user_info', {})
    u_type = str(user_info.get('UserType', '')).strip().lower()
    uid = user_info.get('UserID')
    if not uid:
        return None, Response({'Success': False, 'Message': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)
    if u_type not in ('admin', 'superadmin'):
        return None, Response({'Success': False, 'Message': 'Access denied. Operations Administrator privileges required.'}, status=status.HTTP_403_FORBIDDEN)
    return uid, None


@api_view(['POST'])
@throttle_classes([OTPRateThrottle])
@permission_classes([AllowAny])
def contact_us_submit(request):
    """Public endpoint to persist Contact Us submissions safely with XSS sanitization."""
    data = {
        'name': request.data.get('name', ''),
        'email': request.data.get('email', ''),
        'phone': request.data.get('phone', ''),
        'message': request.data.get('message', ''),
    }
    serializer = ContactInquirySerializer(data=data)
    if not serializer.is_valid():
        return Response({'Success': False, 'Message': 'Please check the highlighted fields.', 'Errors': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

    inquiry = serializer.save(status='NEW')
    return Response({
        'Success': True,
        'Message': 'Your message was successfully sent!',
        'id': inquiry.id,
    }, status=status.HTTP_201_CREATED)


@api_view(['GET'])
def admin_contact_inquiries_list(request):
    """List Contact Us inquiries for Operations Admin with search, status filter, and counts."""
    _, err_resp = _require_operations_admin(request)
    if err_resp:
        return err_resp

    qs = ContactInquiry.objects.select_related('handled_by').all().order_by('-created_at')
    counts = {
        'total': qs.count(),
        'new': qs.filter(status='NEW').count(),
        'in_progress': qs.filter(status='IN_PROGRESS').count(),
        'resolved': qs.filter(status='RESOLVED').count(),
    }

    status_filter = (request.query_params.get('status') or '').strip().upper()
    if status_filter and status_filter != 'ALL':
        qs = qs.filter(status=status_filter)

    search_q = (request.query_params.get('search') or '').strip()
    if search_q:
        qs = qs.filter(
            Q(name__icontains=search_q)
            | Q(email__icontains=search_q)
            | Q(phone__icontains=search_q)
            | Q(message__icontains=search_q)
        )

    paginator = StandardResultsSetPagination()
    paginated = paginator.paginate_queryset(qs, request)
    serializer = ContactInquirySerializer(paginated, many=True)
    resp = paginator.get_paginated_response(serializer.data)
    resp.data['counts'] = counts
    return resp


@api_view(['PATCH', 'DELETE'])
def admin_contact_inquiry_detail(request, id):
    """Update status/notes on a Contact Us inquiry or remove it from the Operations inbox."""
    admin_uid, err_resp = _require_operations_admin(request)
    if err_resp:
        return err_resp

    try:
        inquiry = ContactInquiry.objects.get(id=id)
    except ContactInquiry.DoesNotExist:
        return Response({'Success': False, 'Message': 'Contact inquiry not found.'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'DELETE':
        inquiry.delete()
        return Response({'Success': True, 'Message': 'Inquiry deleted.'}, status=status.HTTP_200_OK)

    allowed_statuses = {'NEW', 'IN_PROGRESS', 'RESOLVED'}
    patch_data = {}
    if 'status' in request.data:
        new_status = str(request.data.get('status') or '').strip().upper()
        if new_status not in allowed_statuses:
            return Response({'Success': False, 'Message': 'Invalid status. Expected NEW, IN_PROGRESS, or RESOLVED.'}, status=status.HTTP_400_BAD_REQUEST)
        patch_data['status'] = new_status
    if 'admin_notes' in request.data:
        patch_data['admin_notes'] = request.data.get('admin_notes') or ''

    serializer = ContactInquirySerializer(inquiry, data=patch_data, partial=True)
    if not serializer.is_valid():
        return Response({'Success': False, 'Message': 'Validation failed.', 'Errors': serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

    updated = serializer.save(handled_by_id=admin_uid)
    return Response({'Success': True, 'Message': 'Inquiry updated successfully.', 'inquiry': ContactInquirySerializer(updated).data}, status=status.HTTP_200_OK)


class ServiceProviderViewSet(viewsets.ModelViewSet):
    """Manage Service Provider profile cards linked to existing Technician users, with image upload."""
    queryset = ServiceProvider.objects.select_related('user', 'user__user_type').all().order_by('-created_at', '-id')
    serializer_class = ServiceProviderSerializer
    pagination_class = StandardResultsSetPagination
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    filter_backends = [filters.SearchFilter]
    search_fields = ['name', 'designation', 'contact', 'user__full_name', 'user__mobile_number']

    def get_queryset(self):
        user_info = getattr(self.request, 'user_info', {})
        u_type = str(user_info.get('UserType', '')).strip().lower()
        uid = user_info.get('UserID')
        if not uid:
            return ServiceProvider.objects.none()

        qs = ServiceProvider.objects.select_related('user', 'user__user_type').all().order_by('-created_at', '-id')
        if u_type in ('admin', 'superadmin', 'technician admin', 'technician_admin'):
            active_param = (self.request.query_params.get('active') or '').strip().lower()
            if active_param in ('true', '1', 'active'):
                qs = qs.filter(active=True)
            elif active_param in ('false', '0', 'inactive'):
                qs = qs.filter(active=False)
            return qs

        if u_type == 'technician':
            return qs.filter(user_id=uid, active=True)

        if u_type in ('patient', 'partner'):
            from bookings.models import SlotBookingMaster
            assigned_tech_ids = SlotBookingMaster.objects.filter(
                Q(user_id=uid) | Q(patient__user_id=uid),
                service_provider_id__isnull=False,
            ).values_list('service_provider_id', flat=True).distinct()
            return qs.filter(user_id__in=assigned_tech_ids, active=True)

        return ServiceProvider.objects.none()

    @action(detail=False, methods=['get'], url_path=r'booking/(?P<booking_id>\d+)')
    def by_booking(self, request, booking_id=None):
        """Return the assigned technician's Service Provider card for a specific booking."""
        user_info = getattr(request, 'user_info', {})
        u_type = str(user_info.get('UserType', '')).strip().lower()
        uid = user_info.get('UserID')
        if not uid:
            return Response({'Success': False, 'Message': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

        from bookings.models import SlotBookingMaster
        booking = (
            SlotBookingMaster.objects
            .select_related('patient', 'user', 'service_provider', 'service_provider__service_provider_profile')
            .filter(slot_booking_id=booking_id)
            .first()
        )
        if not booking:
            return Response({'Success': False, 'Message': 'Booking not found.'}, status=status.HTTP_404_NOT_FOUND)

        if u_type in ('admin', 'superadmin', 'technician admin', 'technician_admin'):
            pass
        elif u_type in ('patient', 'partner'):
            if booking.user_id != uid and (not booking.patient or booking.patient.user_id != uid):
                return Response({'Success': False, 'Message': 'Access denied for this booking.'}, status=status.HTTP_403_FORBIDDEN)
        elif u_type == 'technician':
            if booking.service_provider_id != uid:
                return Response({'Success': False, 'Message': 'Access denied for unassigned booking.'}, status=status.HTTP_403_FORBIDDEN)
        else:
            return Response({'Success': False, 'Message': 'Access denied.'}, status=status.HTTP_403_FORBIDDEN)

        card = build_service_provider_card_dict(booking.service_provider, request=request)
        return Response({
            'Success': True,
            'booking_id': booking.slot_booking_id,
            'assigned': bool(booking.service_provider_id),
            'service_provider': card,
        }, status=status.HTTP_200_OK)

    def _prepare_provider_payload(self, request, include_image=True):
        data = request.data.copy()
        if include_image:
            img_file = request.FILES.get('image')
            if img_file:
                err_msg = _validate_and_rename_image_file(img_file, 'image')
                if err_msg:
                    return None, Response({'Success': False, 'Message': err_msg}, status=status.HTTP_400_BAD_REQUEST)
                data['image'] = img_file
            elif isinstance(data.get('image'), str):
                # Never accept stale string URLs back into FileField
                data.pop('image', None)
        return data, None

    def create(self, request, *args, **kwargs):
        _, err_resp = _require_operations_admin(request)
        if err_resp:
            return err_resp

        data, err_resp = self._prepare_provider_payload(request)
        if err_resp:
            return err_resp

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        return Response(self.get_serializer(instance).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        _, err_resp = _require_operations_admin(request)
        if err_resp:
            return err_resp

        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        data, err_resp = self._prepare_provider_payload(request)
        if err_resp:
            return err_resp

        remove_image = str(data.pop('remove_image', '') or '').strip().lower() in ('true', '1', 'yes')
        old_image = instance.image if (data.get('image') or remove_image) else None

        serializer = self.get_serializer(instance, data=data, partial=partial)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()

        if remove_image and not data.get('image') and updated.image:
            updated.image.delete(save=False)
            updated.image = None
            updated.save(update_fields=['image'])
        elif old_image and data.get('image') and old_image.name != updated.image.name:
            old_image.delete(save=False)

        return Response(self.get_serializer(updated).data, status=status.HTTP_200_OK)

    def destroy(self, request, *args, **kwargs):
        _, err_resp = _require_operations_admin(request)
        if err_resp:
            return err_resp
        instance = self.get_object()
        if instance.image:
            instance.image.delete(save=False)
        instance.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
