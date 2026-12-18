from django.contrib import admin, messages

from app.admin import admin_site
from notification.models import FCMToken
from notification.notification import send_notifications
from unfold.admin import ModelAdmin

class FCMTokenAdmin(ModelAdmin):
    search_fields = ("client__client_name",)
    list_filter = ("client__client_name",)
    list_display = ("token", "client__client_name", "created_at", "last_used_at")
    actions = ["send_push_notification"]

    @admin.action(description="📨 Отправить уведомление выбранным токенам")
    def send_push_notification(self, request, queryset):
        """
        Отправить уведомление только тем клиентам, чьи токены выбраны в админке.
        """
        try:
            notified_clients, sent_messages = send_notifications(
                queryset.select_related("client")
            )

            if sent_messages:
                self.message_user(
                    request,
                    (
                        "✅ Уведомления отправлены: "
                        f"{notified_clients} клиент(ам), {sent_messages} сообщений."
                    ),
                    level=messages.SUCCESS,
                )
            else:
                self.message_user(
                    request,
                    "⚠️ Уведомления не отправлены (ошибка Firebase).",
                    level=messages.WARNING,
                )

        except Exception as e:
            self.message_user(
                request,
                f"🔥 Ошибка при отправке уведомлений: {e}",
                level=messages.ERROR,
            )

admin_site.register(FCMToken, FCMTokenAdmin)