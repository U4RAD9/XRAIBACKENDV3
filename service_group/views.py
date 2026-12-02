from rest_framework import viewsets
from webportal_core.permissions import IsAdminOrReadOnly
from .models import ServiceGroup
from .serializers import ServiceGroupSerializer

class ServiceGroupViewSet(viewsets.ModelViewSet):
    queryset = ServiceGroup.objects.all()
    serializer_class = ServiceGroupSerializer
    permission_classes = [IsAdminOrReadOnly]
