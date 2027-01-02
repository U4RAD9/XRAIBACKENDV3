import re
from django.utils.html import strip_tags
from rest_framework import serializers
from .crypto import mask_sensitive
from .models import User, UserLocationHistory, DPDPConsentLog, TechnicianOnboarding, PartnerProfile, PartnerServiceRate, ContactInquiry, ServiceProvider

class UserSerializer(serializers.ModelSerializer):
    user_type_name = serializers.CharField(source='user_type.user_type_name', read_only=True)
    class Meta:
        model = User
        fields = [
            'id', 'user_type', 'user_type_name', 'user_name', 'mobile_number',
            'is_active', 'added_date', 'updated_date', 'full_name',
            'email', 'gender', 'age', 'first_name', 'last_name',
            'password', 'mpin'
        ]
        extra_kwargs = {
            'password': {'write_only': True, 'required': False},
            'mpin': {'write_only': True, 'required': False}
        }

class UserLocationHistorySerializer(serializers.ModelSerializer):
    class Meta:
        model = UserLocationHistory
        fields = ['user', 'slot_booking', 'latitude', 'longitude', 'timestamp']

class DPDPConsentLogSerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source='user.user_name', read_only=True)
    user_full_name = serializers.CharField(source='user.full_name', read_only=True)

    class Meta:
        model = DPDPConsentLog
        fields = '__all__'


class TechnicianOnboardingSerializer(serializers.ModelSerializer):
    class Meta:
        model = TechnicianOnboarding
        fields = '__all__'
        read_only_fields = [
            'status', 'agreed_rates', 'admin_notes',
            'email_sent', 'email_sent_at', 'reviewed_at', 'reviewed_by'
        ]


class PartnerServiceRateSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source='service.service_name', read_only=True)
    service_group_name = serializers.CharField(source='service_group.service_group_name', read_only=True)

    class Meta:
        model = PartnerServiceRate
        fields = [
            'id', 'partner_profile', 'service_group', 'service_group_name',
            'service', 'service_name', 'fixed_rate', 'is_active',
            'created_at', 'updated_at'
        ]

    def validate_fixed_rate(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Fixed rate cannot be negative.")
        return value


class PartnerProfileSerializer(serializers.ModelSerializer):
    partner_username = serializers.CharField(source='user.user_name', read_only=True)
    partner_full_name = serializers.CharField(source='user.full_name', read_only=True)
    partner_mobile = serializers.CharField(source='user.mobile_number', read_only=True)
    masked_pan = serializers.SerializerMethodField()
    masked_gst = serializers.SerializerMethodField()
    service_rates = PartnerServiceRateSerializer(many=True, read_only=True)

    class Meta:
        model = PartnerProfile
        fields = [
            'id', 'user', 'partner_username', 'partner_full_name', 'partner_mobile',
            'company_name', 'billing_address', 'city', 'state_name', 'state_code', 'pincode',
            'pan_number', 'gst_number', 'masked_pan', 'masked_gst', 'is_gst_applicable',
            'contact_person', 'contact_phone', 'billing_email',
            'payment_terms', 'invoice_prefix', 'notes', 'is_active',
            'service_rates', 'created_at', 'updated_at'
        ]

    def get_masked_pan(self, obj):
        return mask_sensitive(obj.pan_number, 3, 2) if obj.pan_number else ''

    def get_masked_gst(self, obj):
        return mask_sensitive(obj.gst_number, 4, 3) if obj.gst_number else ''

    def validate_user(self, value):
        role_name = (value.user_type.user_type_name if value and value.user_type else '').strip().lower()
        if role_name != 'partner':
            raise serializers.ValidationError("Only users with the 'Partner' role can have a Partner Billing Profile.")
        return value

    def validate_pan_number(self, value):
        val = strip_tags(str(value or '')).strip().upper()
        if val and not re.match(r'^[A-Z]{5}[0-9]{4}[A-Z]$', val):
            raise serializers.ValidationError("Invalid PAN format. Expected 10 characters like AADCU5592R.")
        return val or ''

    def validate_gst_number(self, value):
        val = strip_tags(str(value or '')).strip().upper()
        if val and not re.match(r'^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$', val):
            raise serializers.ValidationError("Invalid GSTIN format. Expected 15 characters like 06AADCU5592R1ZH.")
        return val or ''

    def validate(self, attrs):
        text_fields = [
            'company_name', 'billing_address', 'city', 'state_name',
            'state_code', 'pincode', 'contact_person', 'contact_phone',
            'payment_terms', 'invoice_prefix', 'notes'
        ]
        for field in text_fields:
            if field in attrs and attrs[field] is not None:
                attrs[field] = strip_tags(str(attrs[field])).strip()
        return attrs


class ContactInquirySerializer(serializers.ModelSerializer):
    handled_by_name = serializers.CharField(source='handled_by.full_name', read_only=True)

    class Meta:
        model = ContactInquiry
        fields = [
            'id', 'name', 'email', 'phone', 'message',
            'status', 'admin_notes', 'handled_by', 'handled_by_name',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'handled_by', 'handled_by_name', 'created_at', 'updated_at']

    def validate_name(self, value):
        val = strip_tags(str(value or '')).strip()
        if not val:
            raise serializers.ValidationError("Name is required.")
        return val

    def validate_phone(self, value):
        return strip_tags(str(value or '')).strip()[:20]

    def validate_message(self, value):
        val = strip_tags(str(value or '')).strip()
        if not val:
            raise serializers.ValidationError("Message is required.")
        if len(val) > 5000:
            raise serializers.ValidationError("Message cannot exceed 5000 characters.")
        return val

    def validate_admin_notes(self, value):
        return strip_tags(str(value or '')).strip()


class ServiceProviderSerializer(serializers.ModelSerializer):
    technician_username = serializers.CharField(source='user.user_name', read_only=True)
    technician_mobile = serializers.CharField(source='user.mobile_number', read_only=True)
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = ServiceProvider
        fields = [
            'id', 'user', 'technician_username', 'technician_mobile',
            'name', 'designation', 'age', 'gender', 'experience',
            'contact', 'image', 'image_url', 'about', 'active',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'technician_username', 'technician_mobile', 'image_url', 'created_at', 'updated_at']

    def get_image_url(self, obj):
        if not obj.image:
            return ''
        url = obj.image.url
        request = self.context.get('request')
        if request is not None:
            return request.build_absolute_uri(url)
        return url

    def validate_user(self, value):
        role = (value.user_type.user_type_name if value and value.user_type else '').strip().lower()
        if role != 'technician':
            raise serializers.ValidationError("Selected user must have the Technician role.")
        return value

    def validate(self, attrs):
        for field in ('name', 'designation', 'age', 'gender', 'experience', 'contact', 'about'):
            if field in attrs and attrs[field] is not None:
                attrs[field] = strip_tags(str(attrs[field])).strip()
        if 'name' in attrs and not attrs['name']:
            raise serializers.ValidationError({'name': 'Name is required.'})
        return attrs


def build_service_provider_card_dict(technician_user, request=None):
    """
    Build a consistent Service Provider card dictionary for an assigned Technician User.
    Uses the linked active ServiceProvider card when present, falling back to basic User info.
    """
    if not technician_user:
        return None
    sp = None
    try:
        sp = technician_user.service_provider_profile
    except Exception:
        sp = ServiceProvider.objects.filter(user=technician_user).first()

    if sp and sp.active:
        return ServiceProviderSerializer(sp, context={'request': request}).data

    return {
        'id': None,
        'user': technician_user.id,
        'technician_username': technician_user.user_name,
        'technician_mobile': technician_user.mobile_number or '',
        'name': technician_user.full_name or technician_user.user_name,
        'designation': 'Technician',
        'age': str(technician_user.age) if technician_user.age is not None else '',
        'gender': technician_user.gender or '',
        'experience': '',
        'contact': technician_user.mobile_number or '',
        'image': '',
        'image_url': '',
        'about': '',
        'active': True,
    }
