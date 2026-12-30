from django.db import models
from django.utils import timezone
from users.models import User, EncryptedCharField, PartnerProfile
from patients.models import Patient
from locations.models import Location
from service_group.models import ServiceGroup
from services.models import Service
from slots.models import SlotMaster

class SlotBookingMaster(models.Model):
    slot_booking_id = models.AutoField(primary_key=True)
    slot = models.ForeignKey(SlotMaster, on_delete=models.SET_NULL, null=True, blank=True, db_column='slot_id')
    slot_type_id = models.IntegerField(null=True, blank=True)
    service_type_id = models.IntegerField(null=True, blank=True)
    service_provider = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, db_column='service_provider_id', related_name='service_provider_bookings')
    slot_booking_datetime = models.DateTimeField(null=True, blank=True)
    phone_number = models.CharField(max_length=20, null=True, blank=True)
    patient_name = models.CharField(max_length=255, null=True, blank=True)
    age = models.IntegerField(null=True, blank=True)
    weight = models.IntegerField(null=True, blank=True)
    gender = models.CharField(max_length=10, null=True, blank=True)
    address = models.TextField(null=True, blank=True)
    alternate_mobile_number = models.CharField(max_length=20, null=True, blank=True)
    email = models.EmailField(null=True, blank=True)
    created_date = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    service_group = models.ForeignKey(ServiceGroup, on_delete=models.SET_NULL, null=True, blank=True, db_column='service_group_id')
    payment_method = models.CharField(max_length=50, null=True, blank=True)
    prescription_filename = models.CharField(max_length=255, null=True, blank=True)
    extension = models.CharField(max_length=10, null=True, blank=True)
    patient = models.ForeignKey(Patient, on_delete=models.SET_NULL, null=True, blank=True, db_column='patient_id')
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, db_column='user_id', related_name='user_bookings')
    service_filename = models.CharField(max_length=255, null=True, blank=True)
    service_extension = models.CharField(max_length=10, null=True, blank=True)
    report_filename = models.CharField(max_length=255, null=True, blank=True)
    report_extension = models.CharField(max_length=10, null=True, blank=True)
    upload_or_click_photo = models.CharField(max_length=50, null=True, blank=True)
    payment_status = models.CharField(max_length=50, null=True, blank=True)
    status = models.CharField(max_length=50, null=True, blank=True)
    machine_id = models.IntegerField(null=True, blank=True)
    location = models.ForeignKey(Location, on_delete=models.SET_NULL, null=True, blank=True, db_column='location_id')
    is_active = models.BooleanField(default=True)
    consent_given = models.BooleanField(default=False)
    external_id = models.IntegerField(null=True, blank=True)
    latitude = models.DecimalField(max_digits=18, decimal_places=10, null=True, blank=True)
    longitude = models.DecimalField(max_digits=18, decimal_places=10, null=True, blank=True)
    net_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    item_discount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    invoice_discount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    gross_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    booking_address = models.TextField(null=True, blank=True)
    start_datetime = models.DateTimeField(null=True, blank=True)
    end_datetime = models.DateTimeField(null=True, blank=True)
    start_latitude = models.DecimalField(max_digits=18, decimal_places=10, null=True, blank=True)
    start_longitude = models.DecimalField(max_digits=18, decimal_places=10, null=True, blank=True)
    end_latitude = models.DecimalField(max_digits=18, decimal_places=10, null=True, blank=True)
    end_longitude = models.DecimalField(max_digits=18, decimal_places=10, null=True, blank=True)
    technician_status = models.CharField(max_length=50, null=True, blank=True)
    payment_id = models.CharField(max_length=100, null=True, blank=True)
    order_id = models.CharField(max_length=100, null=True, blank=True)
    signature_id = models.CharField(max_length=100, null=True, blank=True)
    is_read = models.BooleanField(null=True, blank=True)

    def __str__(self):
        name = self.patient_name
        if not name and self.patient and hasattr(self.patient, 'patient_name') and self.patient.patient_name:
            name = self.patient.patient_name
        if not name and self.user:
            name = self.user.full_name or self.user.user_name
        name = name or 'Patient'

        phone = (
            self.phone_number or
            self.alternate_mobile_number or
            (self.patient.alternate_mobile_number if self.patient else None) or
            (self.user.mobile_number if self.user else None)
        )
        phone_str = f" ({phone})" if phone else ""
        return f"Booking #{self.slot_booking_id} - {name}{phone_str}"

class SlotBookingDetails(models.Model):
    slot_booking_det_id = models.AutoField(primary_key=True)
    slot_booking = models.ForeignKey(SlotBookingMaster, on_delete=models.CASCADE, db_column='slot_booking_id', null=True, blank=True)
    service = models.ForeignKey(Service, on_delete=models.SET_NULL, null=True, blank=True, db_column='service_type_id')
    service_group = models.ForeignKey(ServiceGroup, on_delete=models.SET_NULL, null=True, blank=True, db_column='service_group_id')
    price = models.IntegerField(null=True, blank=True)
    price_discount = models.IntegerField(null=True, blank=True)
    promocode = models.CharField(max_length=50, null=True, blank=True)
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    service_filename = models.CharField(max_length=255, null=True, blank=True)
    service_extension = models.CharField(max_length=10, null=True, blank=True)
    report_filename = models.CharField(max_length=255, null=True, blank=True)
    report_extension = models.CharField(max_length=10, null=True, blank=True)

    def __str__(self):
        svc = self.service.service_name if self.service else 'Service'
        if self.slot_booking:
            p_name = self.slot_booking.patient_name or (self.slot_booking.patient.patient_name if self.slot_booking.patient and hasattr(self.slot_booking.patient, 'patient_name') and self.slot_booking.patient.patient_name else 'Patient')
            return f"Booking #{self.slot_booking.slot_booking_id} | {p_name} - {svc} (Det #{self.slot_booking_det_id})"
        return f"{svc} (Det #{self.slot_booking_det_id})"

class SlotBookingFile(models.Model):
    id = models.AutoField(primary_key=True)
    slot_booking_detail = models.ForeignKey(SlotBookingDetails, on_delete=models.CASCADE, related_name='files')
    file_type = models.CharField(max_length=20) # 'Service' or 'Report'
    file_name = models.CharField(max_length=255)
    file_extension = models.CharField(max_length=10)
    uploaded_on = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.file_type}: {self.file_name} (ID: {self.id})"


def _num_to_words_indian(n):
    ones = [
        '', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine',
        'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen',
        'Seventeen', 'Eighteen', 'Nineteen'
    ]
    tens = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']

    def two_digits(num):
        if num < 20:
            return ones[num]
        return (tens[num // 10] + (' ' + ones[num % 10] if num % 10 else '')).strip()

    def three_digits(num):
        parts = []
        if num // 100:
            parts.append(ones[num // 100] + ' Hundred')
        if num % 100:
            parts.append(two_digits(num % 100))
        return ' '.join(parts).strip()

    if n == 0:
        return 'Zero'

    parts = []
    crore = n // 10000000
    n %= 10000000
    lakh = n // 100000
    n %= 100000
    thousand = n // 1000
    rem = n % 1000

    if crore:
        parts.append(_num_to_words_indian(crore) + ' Crore')
    if lakh:
        parts.append(two_digits(lakh) + ' Lakh')
    if thousand:
        parts.append(two_digits(thousand) + ' Thousand')
    if rem:
        parts.append(three_digits(rem))
    return ' '.join(parts).strip()


def amount_to_inr_words(amount):
    """Formats numeric INR amount into Indian numbering words (e.g. 'INR Two Thousand Six Hundred Rupees Only')."""
    try:
        val = round(float(amount or 0), 2)
    except (TypeError, ValueError):
        return 'INR Zero Rupees Only'

    rupees = int(val)
    paise = int(round((val - rupees) * 100))
    rupee_words = _num_to_words_indian(rupees)
    if paise > 0:
        paise_words = _num_to_words_indian(paise)
        return f"INR {rupee_words} Rupees and {paise_words} Paise Only"
    return f"INR {rupee_words} Rupees Only"


def generate_u4rad_invoice_number(prefix=None, invoice_date=None):
    """
    Generates sequential financial-year invoice numbers matching 'U4RAD/X/001/26-27'.
    """
    dt = invoice_date or timezone.localdate()
    fy_start = dt.year if dt.month >= 4 else dt.year - 1
    fy_code = f"{str(fy_start)[-2:]}-{str(fy_start + 1)[-2:]}"
    base_prefix = (prefix or 'U4RAD/X').strip().rstrip('/')
    full_prefix = f"{base_prefix}/"
    suffix = f"/{fy_code}"

    existing = PartnerInvoice.objects.filter(
        invoice_number__startswith=full_prefix,
        invoice_number__endswith=suffix
    ).values_list('invoice_number', flat=True)

    max_seq = 0
    for inv_no in existing:
        try:
            middle = inv_no[len(full_prefix):-len(suffix)]
            seq = int(middle)
            if seq > max_seq:
                max_seq = seq
        except (ValueError, IndexError):
            pass

    next_seq = max_seq + 1
    candidate = f"{full_prefix}{next_seq:03d}{suffix}"
    while PartnerInvoice.objects.filter(invoice_number=candidate).exists():
        next_seq += 1
        candidate = f"{full_prefix}{next_seq:03d}{suffix}"
    return candidate


class PartnerInvoice(models.Model):
    STATUS_CHOICES = [
        ('DRAFT', 'Draft'),
        ('ISSUED', 'Issued / Unpaid'),
        ('PARTIALLY_PAID', 'Partially Paid'),
        ('PAID', 'Paid'),
        ('CANCELLED', 'Cancelled'),
    ]

    id = models.AutoField(primary_key=True)
    invoice_number = models.CharField(max_length=80, unique=True, db_index=True)
    partner_profile = models.ForeignKey(PartnerProfile, on_delete=models.PROTECT, related_name='invoices')
    partner_user = models.ForeignKey(User, on_delete=models.PROTECT, related_name='partner_invoices')

    invoice_date = models.DateField(default=timezone.localdate)
    period_from = models.DateField()
    period_to = models.DateField()

    # Buyer snapshot at time of invoice generation
    buyer_name = models.CharField(max_length=255)
    buyer_address = models.TextField(blank=True, default='')
    buyer_state_name = models.CharField(max_length=100, blank=True, default='')
    buyer_state_code = models.CharField(max_length=20, blank=True, default='')
    buyer_pan = EncryptedCharField(blank=True, null=True)
    buyer_gst = EncryptedCharField(blank=True, null=True)

    # U4RAD Invoice Header Metadata
    payment_terms = models.CharField(max_length=100, default='15 Days')
    delivery_note = models.CharField(max_length=150, blank=True, default='')
    supplier_ref = models.CharField(max_length=150, blank=True, default='')
    other_references = models.CharField(max_length=150, blank=True, default='')
    buyers_order_no = models.CharField(max_length=150, blank=True, default='')
    buyers_order_date = models.DateField(null=True, blank=True)
    despatch_doc_no = models.CharField(max_length=150, blank=True, default='')
    delivery_note_date = models.DateField(null=True, blank=True)
    despatched_through = models.CharField(max_length=150, blank=True, default='')
    destination = models.CharField(max_length=150, blank=True, default='')
    terms_of_delivery = models.TextField(blank=True, default='')

    # Pricing & Tax Totals (computed server-side)
    pricing_mode = models.CharField(max_length=30, default='booking_net_amount')
    taxable_value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    amount_in_words = models.CharField(max_length=500, blank=True, default='')
    total_cases = models.IntegerField(default=0)

    # Payment & Lifecycle Status
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='ISSUED', db_index=True)
    paid_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    paid_date = models.DateField(null=True, blank=True)
    payment_reference = models.CharField(max_length=150, blank=True, default='')
    notes = models.TextField(blank=True, default='')

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_partner_invoices')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'partner_invoices'
        ordering = ['-invoice_date', '-id']
        indexes = [
            models.Index(fields=['partner_profile', 'invoice_date']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"{self.invoice_number} - {self.buyer_name} (₹{self.total_amount})"


class PartnerInvoiceLineItem(models.Model):
    id = models.AutoField(primary_key=True)
    invoice = models.ForeignKey(PartnerInvoice, on_delete=models.CASCADE, related_name='items')
    service_group = models.ForeignKey(ServiceGroup, on_delete=models.SET_NULL, null=True, blank=True)
    description = models.CharField(max_length=255)
    cases_count = models.IntegerField(default=0)
    period_label = models.CharField(max_length=100, blank=True, default='')
    unit_rate = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    booking_ids = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = 'partner_invoice_items'
        ordering = ['id']

    def __str__(self):
        return f"{self.description} ({self.cases_count} cases) - ₹{self.amount}"


class Wallet(models.Model):
    id = models.AutoField(primary_key=True)
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='wallet')
    balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'user_wallets'

    def __str__(self):
        return f"Wallet(user={self.user_id}, balance={self.balance})"


class WalletRecharge(models.Model):
    STATUS_CHOICES = [
        ('CREATED', 'Created'),
        ('SUCCESS', 'Success'),
        ('FAILED', 'Failed'),
        ('EXPIRED', 'Expired'),
    ]

    id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='wallet_recharges')
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=10, default='INR')
    order_id = models.CharField(max_length=120, unique=True)
    payment_id = models.CharField(max_length=120, null=True, blank=True, db_index=True)
    signature_id = models.CharField(max_length=255, null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='CREATED', db_index=True)
    failure_reason = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'wallet_recharges'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['user', 'status']),
        ]

    def __str__(self):
        return f"Recharge({self.order_id} - {self.user_id} - ₹{self.amount} [{self.status}])"


class WalletTransaction(models.Model):
    TX_TYPE_CHOICES = [
        ('CREDIT', 'Credit'),
        ('DEBIT', 'Debit'),
    ]

    id = models.AutoField(primary_key=True)
    wallet = models.ForeignKey(Wallet, on_delete=models.CASCADE, related_name='transactions')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='wallet_transactions')
    tx_type = models.CharField(max_length=10, choices=TX_TYPE_CHOICES, db_index=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    balance_after = models.DecimalField(max_digits=14, decimal_places=2)
    reference_type = models.CharField(max_length=30, default='RECHARGE')
    recharge = models.ForeignKey(WalletRecharge, on_delete=models.SET_NULL, null=True, blank=True, related_name='wallet_transactions')
    booking = models.ForeignKey(SlotBookingMaster, on_delete=models.SET_NULL, null=True, blank=True, related_name='wallet_transactions')
    description = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'wallet_transactions'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['user', 'created_at']),
        ]

    def __str__(self):
        return f"{self.tx_type} ₹{self.amount} (user={self.user_id})"


class PaymentTransaction(models.Model):
    PURPOSE_CHOICES = [
        ('BOOKING', 'Booking'),
        ('RECHARGE', 'Recharge'),
    ]
    STATUS_CHOICES = [
        ('CREATED', 'Created'),
        ('CAPTURED', 'Captured'),
        ('FAILED', 'Failed'),
        ('EXPIRED', 'Expired'),
    ]

    id = models.AutoField(primary_key=True)
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES, db_index=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='payment_transactions')
    booking = models.ForeignKey(SlotBookingMaster, on_delete=models.SET_NULL, null=True, blank=True, related_name='payment_transactions')
    recharge = models.ForeignKey(WalletRecharge, on_delete=models.SET_NULL, null=True, blank=True, related_name='payment_transactions')
    order_id = models.CharField(max_length=120, unique=True)
    payment_id = models.CharField(max_length=120, null=True, blank=True, db_index=True)
    signature_id = models.CharField(max_length=255, null=True, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=10, default='INR')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='CREATED', db_index=True)
    verified_via = models.CharField(max_length=20, blank=True, default='')
    raw_payload = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'payment_transactions'
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['booking', 'status']),
            models.Index(fields=['user', 'created_at']),
        ]

    def __str__(self):
        return f"PaymentTransaction({self.purpose} | {self.order_id} | {self.status})"
