from django import forms
from django.shortcuts import redirect, render

from .services import set_schedule


def upload_and_parse_html(admin_instance):
    def view(request):
        if request.method == "POST":
            uploaded_file = request.FILES.get("html_file")
            send_notifications = request.POST.get("send_notifications") == "on"

            if not uploaded_file:
                admin_instance.message_user(
                    request, "Файл не был загружен.", level="error"
                )
                return redirect(".")

            if not uploaded_file.name.endswith(".html"):
                admin_instance.message_user(
                    request, "Файл должен иметь расширение .html", level="error"
                )
                return redirect(".")

            content_type = uploaded_file.content_type
            if content_type not in ("text/html", "application/octet-stream"):
                admin_instance.message_user(
                    request,
                    f"Неверный тип содержимого файла: {content_type}",
                    level="error",
                )
                return redirect(".")

            try:
                content = uploaded_file.read().decode("windows-1251", errors="replace")

                result = set_schedule(content, uploaded_file, send_notifications)

                if result.has_changes:
                    admin_instance.message_user(
                        request,
                        (
                            "Расписание успешно загружено и сохранено. "
                            f"Обновлено клиентов: {result.updated_clients}."
                        ),
                        level="success",
                    )

                    if send_notifications:
                        if result.notifications_sent:
                            admin_instance.message_user(
                                request,
                                (
                                    "📢 Уведомления отправлены: "
                                    f"{result.notified_clients} клиент(ам), "
                                    f"{result.notifications_sent} сообщений."
                                ),
                                level="info",
                            )
                        else:
                            admin_instance.message_user(
                                request,
                                (
                                    "Изменения сохранены, но уведомления не отправлены "
                                    "(нет FCM-токенов или ошибка Firebase)."
                                ),
                                level="warning",
                            )
                else:
                    admin_instance.message_user(
                        request,
                        (
                            "Расписание загружено, но изменений нет — "
                            "обновление клиентов и уведомления не отправлялись."
                        ),
                        level="info",
                    )

            except Exception as e:
                admin_instance.message_user(request, f"Ошибка: {str(e)}", level="error")
                return redirect(".")

        class UploadFileForm(forms.Form):
            html_file = forms.FileField(label="Выберите HTML файл")

        form = UploadFileForm()
        return render(
            request,
            "admin/schedule/add.html",
            {
                **admin_instance.each_context(request),
                "form": form,
            },
        )

    return view
