from rest_framework import serializers
from .models import Patient
from bookings.models import SlotBookingMaster

class PatientSerializer(serializers.ModelSerializer):
    booking_count = serializers.SerializerMethodField()
    mobile_number = serializers.SerializerMethodField()

    class Meta:
        model = Patient
        fields = '__all__'

    def get_booking_count(self, obj):
        return SlotBookingMaster.objects.filter(patient=obj).count()

    def get_mobile_number(self, obj):
        if obj.user_id and obj.user and obj.user.mobile_number:
            return obj.user.mobile_number
        return obj.alternate_mobile_number or ''
