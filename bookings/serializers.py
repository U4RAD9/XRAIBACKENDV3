from rest_framework import serializers
from users.crypto import mask_sensitive
from .models import SlotBookingMaster, SlotBookingDetails, PartnerInvoice, PartnerInvoiceLineItem

class SlotBookingMasterSerializer(serializers.ModelSerializer):
    class Meta:
        model = SlotBookingMaster
        fields = '__all__'

class SlotBookingDetailsSerializer(serializers.ModelSerializer):
    class Meta:
        model = SlotBookingDetails
        fields = '__all__'


class PartnerInvoiceLineItemSerializer(serializers.ModelSerializer):
    service_group_name = serializers.CharField(source='service_group.service_group_name', read_only=True)

    class Meta:
        model = PartnerInvoiceLineItem
        fields = [
            'id', 'service_group', 'service_group_name', 'description',
            'cases_count', 'period_label', 'unit_rate', 'amount', 'booking_ids'
        ]


class PartnerInvoiceSerializer(serializers.ModelSerializer):
    items = PartnerInvoiceLineItemSerializer(many=True, read_only=True)
    partner_username = serializers.CharField(source='partner_user.user_name', read_only=True)
    masked_buyer_pan = serializers.SerializerMethodField()
    masked_buyer_gst = serializers.SerializerMethodField()

    class Meta:
        model = PartnerInvoice
        fields = [
            'id', 'invoice_number', 'partner_profile', 'partner_user', 'partner_username',
            'invoice_date', 'period_from', 'period_to',
            'buyer_name', 'buyer_address', 'buyer_state_name', 'buyer_state_code',
            'buyer_pan', 'buyer_gst', 'masked_buyer_pan', 'masked_buyer_gst',
            'payment_terms', 'delivery_note', 'supplier_ref', 'other_references',
            'buyers_order_no', 'buyers_order_date', 'despatch_doc_no', 'delivery_note_date',
            'despatched_through', 'destination', 'terms_of_delivery',
            'pricing_mode', 'taxable_value', 'gst_rate', 'tax_amount', 'total_amount',
            'amount_in_words', 'total_cases', 'status', 'paid_amount', 'paid_date',
            'payment_reference', 'notes', 'items', 'created_by', 'created_at', 'updated_at'
        ]

    def get_masked_buyer_pan(self, obj):
        return mask_sensitive(obj.buyer_pan, 3, 2) if obj.buyer_pan else ''

    def get_masked_buyer_gst(self, obj):
        return mask_sensitive(obj.buyer_gst, 4, 3) if obj.buyer_gst else ''
