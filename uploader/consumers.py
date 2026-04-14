import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.contrib.auth.models import AnonymousUser, User
from django.utils import timezone

from .models import ChatMessage, ChatRoom, FileActivity


class SupportChatConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.user = self.scope.get("user")
        self.room_id = self.scope["url_route"]["kwargs"]["room_id"]
        self.room = await self._get_room(self.room_id)
        if not self.room or not await self._can_access_room(self.user, self.room):
            await self.close()
            return

        self.group_name = f"support_room_{self.room_id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None):
        if text_data is None:
            return
        payload = json.loads(text_data)
        message = (payload.get("message") or "").strip()
        if not message:
            return

        serialized = await self._store_message(self.room_id, self.user.id, message)
        await self.channel_layer.group_send(
            self.group_name,
            {"type": "chat_message", "payload": serialized},
        )

    async def chat_message(self, event):
        await self.send(text_data=json.dumps(event["payload"]))

    @database_sync_to_async
    def _get_room(self, room_id):
        try:
            return ChatRoom.objects.select_related("user", "assigned_admin").get(id=room_id)
        except ChatRoom.DoesNotExist:
            return None

    @database_sync_to_async
    def _can_access_room(self, user, room):
        if not user or isinstance(user, AnonymousUser) or not user.is_authenticated:
            return False
        profile = getattr(user, "profile", None)
        is_admin = user.is_staff or user.is_superuser or bool(profile and profile.is_admin)
        return is_admin or room.user_id == user.id

    @database_sync_to_async
    def _store_message(self, room_id, sender_id, text):
        room = ChatRoom.objects.select_related("user", "assigned_admin").get(id=room_id)
        sender = User.objects.get(id=sender_id)
        profile = getattr(sender, "profile", None)
        is_admin = sender.is_staff or sender.is_superuser or bool(profile and profile.is_admin)

        message = ChatMessage.objects.create(room=room, sender=sender, message=text)
        room.last_message_at = message.created_at
        room.status = ChatRoom.STATUS_OPEN
        if is_admin and room.assigned_admin_id is None:
            room.assigned_admin = sender
        room.save(update_fields=["last_message_at", "status", "assigned_admin", "updated_at"])

        if profile:
            profile.last_seen_at = timezone.now()
            profile.save(update_fields=["last_seen_at"])

        FileActivity.objects.create(
            user=sender,
            action="chat",
            metadata={"room_id": room.id, "preview": text[:80]},
        )
        return {
            "id": message.id,
            "message": message.message,
            "sender": sender.get_full_name() or sender.username,
            "sender_username": sender.username,
            "sender_role": "Admin" if is_admin else "Member",
            "is_admin": is_admin,
            "created_at": timezone.localtime(message.created_at).strftime("%b %d, %H:%M"),
        }
