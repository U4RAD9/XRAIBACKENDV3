from django.db.models import Q


STAFF_CREATOR_ROLES = frozenset({
    'admin',
    'superadmin',
    'technician admin',
    'technician_admin',
})


def normalize_mobile_10(raw_mobile):
    """Return normalized trailing 10-digit phone string, or empty string if shorter than 10 digits."""
    digits = ''.join(ch for ch in str(raw_mobile or '') if ch.isdigit())
    if len(digits) < 10:
        return ''
    return digits[-10:]


def is_unowned_or_staff_user(user_obj):
    """Return True when a record has no owner yet or was attributed to an internal operations/admin account."""
    if user_obj is None:
        return True
    role_name = ''
    if getattr(user_obj, 'user_type', None):
        role_name = str(user_obj.user_type.user_type_name or '').strip().lower()
    return role_name in STAFF_CREATOR_ROLES


def is_patient_role_user(user_obj):
    """Return True when the given User belongs to the Patient role."""
    if user_obj is None or not getattr(user_obj, 'user_type', None):
        return False
    return str(user_obj.user_type.user_type_name or '').strip().lower() == 'patient'


def find_patient_user_by_mobile(raw_mobile):
    """Look up an active Patient-role User matching the given phone number (10-digit normalized)."""
    from users.models import User

    norm10 = normalize_mobile_10(raw_mobile)
    if not norm10:
        return None

    candidates = (
        User.objects
        .select_related('user_type')
        .filter(
            user_type__user_type_name__iexact='Patient',
            is_active=True,
        )
        .filter(Q(mobile_number__endswith=norm10) | Q(user_name__endswith=norm10))
        .order_by('-id')
    )
    for cand in candidates:
        if normalize_mobile_10(cand.mobile_number) == norm10 or normalize_mobile_10(cand.user_name) == norm10:
            return cand
    return None


def sync_patient_records_for_user(user_obj):
    """
    Attach unowned or operations-created Patient and SlotBookingMaster records matching
    a registered Patient user's verified mobile number so operation bookings appear in their portal.
    Never reassigns records owned by Partners or other Patient accounts.
    """
    if not is_patient_role_user(user_obj):
        return 0

    norm10 = normalize_mobile_10(user_obj.mobile_number or user_obj.user_name)
    if not norm10:
        return 0

    from patients.models import Patient
    from bookings.models import SlotBookingMaster

    synced_count = 0

    # 1. Link unowned/staff Patient records whose mobile matches this Patient user
    candidate_patients = (
        Patient.objects
        .select_related('user', 'user__user_type')
        .filter(alternate_mobile_number__endswith=norm10)
    )
    matched_patient_ids = []
    for pat in candidate_patients:
        if normalize_mobile_10(pat.alternate_mobile_number) != norm10:
            continue
        if is_unowned_or_staff_user(pat.user):
            Patient.objects.filter(patient_id=pat.patient_id).update(user=user_obj)
            matched_patient_ids.append(pat.patient_id)
            synced_count += 1
        elif pat.user_id == user_obj.id:
            matched_patient_ids.append(pat.patient_id)

    # 2. Link unowned/staff SlotBookingMaster records linked to matched patients OR matching phone fields
    phone_q = (
        Q(phone_number__endswith=norm10)
        | Q(alternate_mobile_number__endswith=norm10)
        | Q(patient__alternate_mobile_number__endswith=norm10)
    )
    if matched_patient_ids:
        phone_q = phone_q | Q(patient_id__in=matched_patient_ids)

    candidate_bookings = (
        SlotBookingMaster.objects
        .select_related('user', 'user__user_type', 'patient', 'patient__user', 'patient__user__user_type')
        .filter(phone_q)
    )
    for booking in candidate_bookings:
        phone_matches = (
            (booking.patient_id in matched_patient_ids)
            or normalize_mobile_10(booking.phone_number) == norm10
            or normalize_mobile_10(booking.alternate_mobile_number) == norm10
            or (booking.patient and normalize_mobile_10(booking.patient.alternate_mobile_number) == norm10)
        )
        if not phone_matches:
            continue

        if booking.patient and is_unowned_or_staff_user(booking.patient.user):
            Patient.objects.filter(patient_id=booking.patient_id).update(user=user_obj)

        if is_unowned_or_staff_user(booking.user):
            SlotBookingMaster.objects.filter(slot_booking_id=booking.slot_booking_id).update(user=user_obj)
            synced_count += 1

    return synced_count


def ensure_patient_profile_for_user(user_obj):
    """
    Guarantee a registered Patient user has at least one Patient profile record after signup/sync
    so Operations staff can immediately find and book for them without re-creating duplicate records.
    """
    if not is_patient_role_user(user_obj):
        return None

    from patients.models import Patient

    existing = Patient.objects.filter(user=user_obj).first()
    if existing:
        return existing

    return Patient.objects.create(
        user=user_obj,
        patient_name=user_obj.full_name or user_obj.user_name,
        alternate_mobile_number=user_obj.mobile_number or '',
        email=user_obj.email or None,
        gender=user_obj.gender or None,
        age=user_obj.age,
    )


def sync_patient_instance(patient):
    """When Operations creates/updates an unowned Patient, link it to any matching Patient User by phone."""
    if not patient or not is_unowned_or_staff_user(getattr(patient, 'user', None)):
        return getattr(patient, 'user', None)

    matched_user = find_patient_user_by_mobile(patient.alternate_mobile_number)
    if not matched_user:
        return None

    from patients.models import Patient
    from bookings.models import SlotBookingMaster

    Patient.objects.filter(patient_id=patient.patient_id).update(user=matched_user)
    patient.user = matched_user

    # Also sync any unowned/staff bookings already pointing to this Patient
    for booking in SlotBookingMaster.objects.select_related('user', 'user__user_type').filter(patient_id=patient.patient_id):
        if is_unowned_or_staff_user(booking.user):
            SlotBookingMaster.objects.filter(slot_booking_id=booking.slot_booking_id).update(user=matched_user)

    return matched_user


def sync_booking_instance(booking):
    """
    When Operations saves/updates a booking, backfill patient snapshot fields and auto-link
    unowned/staff Patient and Booking records to the Patient's registered User account.
    """
    if not booking:
        return None

    from patients.models import Patient
    from bookings.models import SlotBookingMaster

    pat = getattr(booking, 'patient', None)
    update_fields = {}

    if pat:
        snapshot_map = {
            'patient_name': pat.patient_name,
            'age': pat.age,
            'weight': pat.weight,
            'gender': pat.gender,
            'alternate_mobile_number': pat.alternate_mobile_number,
            'phone_number': pat.alternate_mobile_number,
            'email': pat.email,
        }
        for field, pat_val in snapshot_map.items():
            if not getattr(booking, field, None) and pat_val not in (None, ''):
                setattr(booking, field, pat_val)
                update_fields[field] = pat_val

    target_user = None
    if pat and pat.user and not is_unowned_or_staff_user(pat.user):
        target_user = pat.user
    else:
        for raw_phone in (
            booking.phone_number,
            booking.alternate_mobile_number,
            pat.alternate_mobile_number if pat else None,
        ):
            target_user = find_patient_user_by_mobile(raw_phone)
            if target_user:
                break

    if target_user:
        if pat and is_unowned_or_staff_user(pat.user):
            Patient.objects.filter(patient_id=pat.patient_id).update(user=target_user)
            pat.user = target_user
        if is_unowned_or_staff_user(booking.user):
            booking.user = target_user
            update_fields['user'] = target_user

    if update_fields:
        SlotBookingMaster.objects.filter(slot_booking_id=booking.slot_booking_id).update(**update_fields)

    return booking.user
