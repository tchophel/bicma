from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("categories", views.CategoryAdminViewSet, basename="admin-category")
router.register("subcategories", views.SubcategoryAdminViewSet, basename="admin-subcategory")
router.register("dzongkhags", views.DzongkhagAdminViewSet, basename="admin-dzongkhag")
for _route, _vs in (("provider-types", views.ProviderTypeAdminViewSet), ("providers", views.ProviderAdminViewSet),
                    ("priorities", views.PriorityAdminViewSet), ("outcomes", views.OutcomeAdminViewSet),
                    ("closure-reasons", views.ClosureReasonAdminViewSet), ("gewogs", views.GewogAdminViewSet), ("channels", views.ReceivingChannelAdminViewSet),
                    ("languages", views.ContentLanguageAdminViewSet)):
    router.register(_route, _vs, basename=f"admin-{_route}")
router.register("form-questions", views.FormQuestionAdminViewSet, basename="admin-form-question")
router.register("audit-logs", views.AuditLogViewSet, basename="admin-audit")

urlpatterns = [
    path("meta/", views.MetaView.as_view()),
    path("notifications/", views.NotificationListView.as_view()),
    path("notifications/read-all/", views.NotificationReadView.as_view()),
    path("notifications/<uuid:pk>/read/", views.NotificationReadView.as_view()),
    path("admin/settings/", views.SettingsView.as_view()),
    path("admin/security-scan/", views.SecurityScanView.as_view()),
    path("admin/storage/", views.StorageView.as_view()),
    path("admin/storage-report/", views.StorageReportView.as_view()),
    path("admin/security-solve/", views.SecuritySolveView.as_view()),
    path("admin/security-report/", views.SecurityReportView.as_view()),
    path("admin/zap/", views.ZapScansView.as_view()),
    path("admin/zap/findings/<uuid:pk>/", views.ZapFindingView.as_view()),
    path("admin/zap/<uuid:pk>/", views.ZapScanDetailView.as_view()),
    path("admin/zap/<uuid:pk>/report/", views.ZapReportView.as_view()),
    path("admin/zap/<uuid:pk>/<str:action>/", views.ZapScanActionView.as_view()),
    path("admin/security-checks/", views.SecurityChecksView.as_view()),
    path("admin/security-checks/config/", views.SecurityChecksConfigView.as_view()),
    path("admin/workflow/", views.WorkflowView.as_view()),
    path("admin/logs/email/<str:pk>/resend/", views.EmailResendView.as_view()),
    path("admin/logs/<str:kind>/", views.LogListView.as_view()),
    path("admin/api-status/", views.ApiStatusView.as_view()),
    path("admin/", include(router.urls)),
]
