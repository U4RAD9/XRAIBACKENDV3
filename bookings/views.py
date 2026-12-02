from rest_framework import viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework import status
import json
import base64
import os
import datetime
import razorpay # type: ignore
from django.conf import settings
from django.utils.timezone import localtime

import uuid
from .models import SlotBookingMaster, SlotBookingDetails, SlotBookingFile
from .serializers import SlotBookingMasterSerializer, SlotBookingDetailsSerializer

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

        if user_type in ['patient', 'partner']:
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
        serializer.save()

    def perform_update(self, serializer):
        self._require_admin_mutation()
        serializer.save()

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

@api_view(['GET'])
@permission_classes([AllowAny])
def get_price(request):
    location_id = request.query_params.get('location_id')
    service_id = request.query_params.get('service_id')
    group_id = request.query_params.get('group_id')
    visit_type_id = request.query_params.get('visit_type_id')

    price = 1500 # Default fallback
    if group_id == '1':
        price = 1000
    elif group_id == '2':
        price = 2500

    try:
        if service_id:
            from price_rate_master.models import PriceRateMaster, PriceRateMasterLocation
            master = PriceRateMaster.objects.filter(service_id=service_id, is_active=True).first()
            if master:
                price = master.price
                if location_id:
                    loc_price = PriceRateMasterLocation.objects.filter(price_rate_master=master, location_id=location_id).first()
                    if loc_price:
                        price = loc_price.custom_price
    except Exception as e:
        print(f"Error fetching price: {e}")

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

        booking = SlotBookingMaster.objects.create(
            user=user,
            patient=patient,
            location=location,
            slot=slot,
            address=address,
            gross_amount=gross_amount,
            net_amount=amount,
            status='Pending',
            payment_status=payment_status,
            payment_method=payment_method,
            consent_given=consent_given
        )
        
        if date:
            # Simple parse or assign date directly if model takes string, but better to set datetime
            # We'll just assign it to slot_booking_datetime for now
            booking.slot_booking_datetime = date
            booking.save()

        for svc_data in services:
            service_id = svc_data.get('service_id')
            price = max(0, int(float(svc_data.get('price') or 0)))
            service_obj = Service.objects.get(service_id=service_id) if service_id else None
            if service_obj:
                SlotBookingDetails.objects.create(
                    slot_booking=booking,
                    service=service_obj,
                    price=price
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
    token_user_type = user_info.get('UserType', '').lower()
    token_user_id = user_info.get('UserID')

    # If the user is not an Admin, strictly force them to only query their own ID
    if token_user_type != 'admin':
        if str(token_user_id) != str(user_id_param):
            return Response({"Success": False, "Message": "Unauthorized access to another patient's data blocked."}, status=status.HTTP_403_FORBIDDEN)
        user_id = token_user_id
    else:
        user_id = user_id_param
    
    from django.db.models import Q
    # Filter bookings where service_provider is NOT NULL and belongs to this user either as creator or patient
    bookings = SlotBookingMaster.objects.filter(
        Q(user_id=user_id) | Q(patient__user_id=user_id),
        service_provider__isnull=False
    ).order_by('-created_date')
    data = []
    for b in bookings:
        details = SlotBookingDetails.objects.filter(slot_booking=b)
        services = [d.service.service_name for d in details if d.service and d.service.service_name]
        services_str = ", ".join(services) if services else "N/A"
        
        # Check if reports exist and get files
        report_files = SlotBookingFile.objects.filter(slot_booking_detail__in=details, file_type='Report')
        reports = [{"filename": r.file_name, "service": r.slot_booking_detail.service.service_name if r.slot_booking_detail.service else "Unknown"} for r in report_files]
        report_exists = len(reports) > 0
        
        data.append({
            "BookingID": b.slot_booking_id,
            "patientName": b.patient.patient_name if b.patient and b.patient.patient_name else (b.patient_name or "N/A"),
            "services": services_str,
            "Date": localtime(b.slot_booking_datetime).strftime('%Y-%m-%d') if b.slot_booking_datetime else (localtime(b.created_date).strftime('%Y-%m-%d') if b.created_date else "N/A"),
            "slot": b.slot.slot_name if b.slot and b.slot.slot_name else "N/A",
            "location": b.location.location_name if b.location and b.location.location_name else "N/A",
            "technician": b.service_provider.full_name if b.service_provider and b.service_provider.full_name else (b.service_provider.user_name if b.service_provider else "N/A"),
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

@api_view(['GET'])
def get_all_bookings(request):
    user_info = getattr(request, 'user_info', {})
    user_type = str(user_info.get('UserType', '')).strip().lower()
    logged_in_user_id = user_info.get('UserID')
    if not logged_in_user_id:
        return Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    date = request.query_params.get('date')
    status_filter = request.query_params.get('status')
    search = request.query_params.get('search')

    query = (
        SlotBookingMaster.objects
        .select_related(
            'patient',
            'user',
            'user__user_type',
            'slot',
            'service_provider',
            'service_group',
        )
        .all()
        .order_by('-created_date')
    )

    # Role-based scoping: non-admins can only see their own records

    if user_type in ['partner', 'patient']:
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

    if date:
        query = query.filter(slot_booking_datetime__date=date)

    if status_filter and status_filter != 'All':
        query = query.filter(status=status_filter)

    if search:
        from django.db.models import Q
        query = query.filter(
            Q(patient__patient_name__icontains=search) |
            Q(patient__alternate_mobile_number__icontains=search) |
            Q(user__mobile_number__icontains=search) |
            Q(slot_booking_id__icontains=search) |
            Q(phone_number__icontains=search)
        )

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
            "grossAmount": float(b.gross_amount) if b.gross_amount else 0.0,
            "invoiceDiscount": float(b.invoice_discount) if b.invoice_discount else 0.0,
            "itemDiscount": float(b.item_discount) if b.item_discount else 0.0,
            "netAmount": float(b.net_amount) if b.net_amount else 0.0,
        })

    return paginator.get_paginated_response(data)

@api_view(['GET'])
def get_booking_details(request, id):
    try:
        b = SlotBookingMaster.objects.get(slot_booking_id=id)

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

@api_view(['POST'])
def create_order(request):
    user_info = getattr(request, 'user_info', {})
    if not user_info.get('UserID'):
        return Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    amount = request.data.get('amount')
    currency = 'INR'
    
    try:
        # Mocking razorpay response
        order = {
            "id": "order_mock12345",
            "amount": int(amount) * 100 if amount else 0,
            "currency": currency
        }
        return Response({"order_id": order['id'], "amount": order['amount']}, status=status.HTTP_200_OK)
    except Exception as e:
        return Response({"error": str(e)}, status=status.HTTP_400_OK)

@api_view(['POST'])
def verify_payment(request):
    user_info = getattr(request, 'user_info', {})
    if not user_info.get('UserID'):
        return Response({"Success": False, "Message": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    razorpay_payment_id = request.data.get('razorpay_payment_id')
    razorpay_order_id = request.data.get('razorpay_order_id')
    razorpay_signature = request.data.get('razorpay_signature')
    return Response({"status": "success", "PaymentID": razorpay_payment_id}, status=status.HTTP_200_OK)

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

        from_date = request.query_params.get('FromDate')
        to_date = request.query_params.get('ToDate')
        
        query = SlotBookingMaster.objects.all()

        if user_type == 'partner':
            query = query.filter(user_id=logged_in_user_id)
        
        if from_date and to_date:
            query = query.filter(slot_booking_datetime__date__gte=from_date, slot_booking_datetime__date__lte=to_date)
            
        pending_bookings = query.filter(status='Pending').count()
        confirmed_bookings = query.filter(status='Booked').count()
        in_progress_bookings = query.filter(status='In Progress').count()
        completed_bookings = query.filter(status='Completed').count()
        
        result = {
            "PendingBookings": pending_bookings,
            "ConfirmedBookings": confirmed_bookings,
            "BookingInProgress": in_progress_bookings,
            "BookingPerformed": completed_bookings,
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
        user_info = getattr(request, 'user_info', {})
        token_user_type = str(user_info.get('UserType', '')).strip().lower()
        
        # Payment status modification is strictly restricted to Administrators (BOLA / IDOR protection)
        if token_user_type not in ['admin', 'superadmin']:
            return Response({'Success': False, 'Message': 'Unauthorized. Administrator access required to modify payment status.'}, status=status.HTTP_403_FORBIDDEN)

        booking = SlotBookingMaster.objects.get(slot_booking_id=id)
        payment_status_val = request.data.get('payment_status', 'Paid')
        booking.payment_status = payment_status_val
        booking.save()
        return Response({'Success': True, 'Message': f'Payment status updated to {payment_status_val}'}, status=status.HTTP_200_OK)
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
        
        amount = data.get('amount')
        if not amount and services:
            amount = sum([max(0.0, float(s.get('price') or 0)) for s in services])
        elif not amount:
            amount = booking.gross_amount

        if amount is not None and float(amount) < 0:
            return Response({"Success": False, "Message": "Amount cannot be negative."}, status=status.HTTP_400_BAD_REQUEST)

        booking.payment_method = payment_method
        booking.gross_amount = amount
        booking.net_amount = amount
        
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

        if services is not None:
            SlotBookingDetails.objects.filter(slot_booking=booking).delete()
            for svc_data in services:
                service_id = svc_data.get('service_id')
                price = max(0, int(float(svc_data.get('price') or 0)))
                service_obj = Service.objects.get(service_id=service_id) if service_id else None
                if service_obj:
                    SlotBookingDetails.objects.create(
                        slot_booking=booking,
                        service=service_obj,
                        price=price
                    )

        return Response({"Success": True, "Message": "Booking updated successfully", "BookingID": booking.slot_booking_id}, status=status.HTTP_200_OK)
    except SlotBookingMaster.DoesNotExist:
        return Response({"Success": False, "Message": "Booking not found"}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({"Success": False, "Message": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
