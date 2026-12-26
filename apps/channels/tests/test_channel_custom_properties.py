import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from apps.channels.models import Channel, ChannelGroup, ChannelGroupM3UAccount, Stream
from apps.m3u.models import M3UAccount
from apps.m3u.tasks import sync_auto_channels

User = get_user_model()


class ChannelCustomPropertiesAPITests(TestCase):
    def setUp(self):
        refresh_task = patch("apps.m3u.signals.refresh_m3u_groups.delay")
        refresh_task.start()
        self.addCleanup(refresh_task.stop)
        M3UAccount.objects.get_or_create(name="custom", defaults={"locked": True})
        self.user = User.objects.create_user(
            username="channel-custom-properties-admin",
            password="test-password",
            user_level=10,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.url = "/api/channels/channels/"

    def test_default_is_empty_object_and_appears_in_list(self):
        channel = Channel.objects.create(name="Metadata channel")
        self.assertEqual(channel.custom_properties, {})
        created = self.client.post(
            self.url, {"name": "API default channel"}, format="json"
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        self.assertEqual(created.data["custom_properties"], {})

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = (
            response.data["results"]
            if isinstance(response.data, dict)
            else response.data
        )
        self.assertEqual(rows[0]["custom_properties"], {})

    def test_create_and_patch_set_replace_and_clear_properties(self):
        created = self.client.post(
            self.url,
            {
                "name": "Metadata channel",
                "custom_properties": {"category": "sports", "notes": ["first"]},
            },
            format="json",
        )

        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        channel_id = created.data["id"]
        self.assertEqual(
            created.data["custom_properties"],
            {"category": "sports", "notes": ["first"]},
        )

        updated = self.client.patch(
            f"{self.url}{channel_id}/",
            {"custom_properties": {"category": "news", "rank": 2}},
            format="json",
        )
        self.assertEqual(updated.status_code, status.HTTP_200_OK)
        self.assertEqual(
            updated.data["custom_properties"], {"category": "news", "rank": 2}
        )
        retrieved = self.client.get(f"{self.url}{channel_id}/")
        self.assertEqual(retrieved.status_code, status.HTTP_200_OK)
        self.assertEqual(
            retrieved.data["custom_properties"], {"category": "news", "rank": 2}
        )
        listed = self.client.get(self.url)
        self.assertEqual(listed.status_code, status.HTTP_200_OK)
        rows = (
            listed.data["results"]
            if isinstance(listed.data, dict)
            else listed.data
        )
        listed_channel = next(row for row in rows if row["id"] == channel_id)
        self.assertEqual(
            listed_channel["custom_properties"], {"category": "news", "rank": 2}
        )

        cleared = self.client.patch(
            f"{self.url}{channel_id}/", {"custom_properties": {}}, format="json"
        )
        self.assertEqual(cleared.status_code, status.HTTP_200_OK)
        self.assertEqual(cleared.data["custom_properties"], {})
        self.assertEqual(
            Channel.objects.get(pk=channel_id).custom_properties,
            {},
        )

    def test_unicode_custom_properties_round_trip_across_api_methods(self):
        original = {
            "café": "Crème brûlée",
            "東京": "東京テレビ",
            "مرحبا": "שלום",
            "emoji": "📺🌍",
        }
        created = self.client.post(
            self.url,
            {"name": "Unicode metadata channel", "custom_properties": original},
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        channel_id = created.data["id"]
        self.assertEqual(created.data["custom_properties"], original)

        listed = self.client.get(self.url)
        rows = (
            listed.data["results"]
            if isinstance(listed.data, dict)
            else listed.data
        )
        listed_channel = next(row for row in rows if row["id"] == channel_id)
        self.assertEqual(listed_channel["custom_properties"], original)

        retrieved = self.client.get(f"{self.url}{channel_id}/")
        self.assertEqual(retrieved.status_code, status.HTTP_200_OK)
        self.assertEqual(retrieved.data["custom_properties"], original)

        patched = {"κλειδί": "São Paulo", "北京": "こんにちは", "שלום": "مرحبا"}
        patch_response = self.client.patch(
            f"{self.url}{channel_id}/",
            {"custom_properties": patched},
            format="json",
        )
        self.assertEqual(patch_response.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_response.data["custom_properties"], patched)

        put_response = self.client.put(
            f"{self.url}{channel_id}/",
            {"name": "Unicode metadata channel updated", "custom_properties": original},
            format="json",
        )
        self.assertEqual(put_response.status_code, status.HTTP_200_OK)
        self.assertEqual(put_response.data["custom_properties"], original)

    def test_put_accepts_an_object(self):
        channel = Channel.objects.create(name="Before PUT")

        response = self.client.put(
            f"{self.url}{channel.id}/",
            {
                "name": "After PUT",
                "custom_properties": {"owner": "user"},
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["custom_properties"], {"owner": "user"})

    def test_put_omitting_custom_properties_preserves_existing_metadata(self):
        existing = {"owner": "user", "labels": ["sports", "live"]}
        channel = Channel.objects.create(
            name="Before PUT", custom_properties=existing
        )

        response = self.client.put(
            f"{self.url}{channel.id}/",
            {"name": "After PUT without metadata"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["custom_properties"], existing)
        channel.refresh_from_db()
        self.assertEqual(channel.custom_properties, existing)

    def test_patch_without_custom_properties_is_a_noop_for_metadata(self):
        channel = Channel.objects.create(
            name="Before PATCH", custom_properties={"category": "sports"}
        )

        response = self.client.patch(
            f"{self.url}{channel.id}/", {"name": "After PATCH"}, format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data["custom_properties"], {"category": "sports"}
        )
        channel.refresh_from_db()
        self.assertEqual(channel.custom_properties, {"category": "sports"})

    def test_custom_properties_at_byte_limit_are_accepted(self):
        channel = Channel.objects.create(name="At-limit metadata channel")
        max_size = 16384
        empty_value = json.dumps(
            {"payload": ""}, ensure_ascii=False, separators=(",", ":")
        )
        payload_size = max_size - len(empty_value.encode("utf-8"))
        at_limit = {"payload": "x" * (payload_size - 2) + "é"}
        serialized = json.dumps(
            at_limit, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        self.assertEqual(len(serialized), max_size)

        response = self.client.patch(
            f"{self.url}{channel.id}/",
            {"custom_properties": at_limit},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["custom_properties"], at_limit)

    def test_oversized_custom_properties_are_rejected(self):
        channel = Channel.objects.create(name="Oversized metadata channel")
        max_size = 16384
        empty_value = json.dumps(
            {"payload": ""}, ensure_ascii=False, separators=(",", ":")
        )
        payload_size = max_size + 1 - len(empty_value.encode("utf-8"))
        just_over_limit = {"payload": "x" * (payload_size - 2) + "é"}
        serialized = json.dumps(
            just_over_limit, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        self.assertEqual(len(serialized), max_size + 1)

        response = self.client.patch(
            f"{self.url}{channel.id}/",
            {"custom_properties": just_over_limit},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("custom_properties", response.data)
        self.assertIn("maximum size", str(response.data["custom_properties"]))

    def test_non_object_and_null_values_are_rejected(self):
        channel = Channel.objects.create(name="Metadata channel")

        for value in ([], "text", 3, None):
            with self.subTest(value=value):
                response = self.client.patch(
                    f"{self.url}{channel.id}/",
                    {"custom_properties": value},
                    format="json",
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("custom_properties", response.data)

                created = self.client.post(
                    self.url,
                    {
                        "name": "Invalid custom properties",
                        "custom_properties": value,
                    },
                    format="json",
                )
                self.assertEqual(created.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn("custom_properties", created.data)


class ChannelCustomPropertiesSyncTests(TestCase):
    def setUp(self):
        refresh_task = patch("apps.m3u.signals.refresh_m3u_groups.delay")
        refresh_task.start()
        self.addCleanup(refresh_task.stop)
        self.user = User.objects.create_user(
            username="channel-custom-properties-sync-admin",
            password="test-password",
            user_level=10,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.account = M3UAccount.objects.create(
            name="Metadata Sync Provider",
            server_url="http://example.com/metadata-sync.m3u",
        )
        self.group = ChannelGroup.objects.create(name="Metadata Sync Group")
        ChannelGroupM3UAccount.objects.create(
            m3u_account=self.account,
            channel_group=self.group,
            enabled=True,
            auto_channel_sync=True,
            auto_sync_channel_start=100,
        )
        self.stream = Stream.objects.create(
            name="Provider channel",
            url="http://example.com/provider-channel.m3u8",
            m3u_account=self.account,
            channel_group=self.group,
            tvg_id="provider.epg",
            last_seen=timezone.now(),
        )

    def _sync(self):
        return sync_auto_channels(
            self.account.id,
            scan_start_time=(timezone.now() - timezone.timedelta(minutes=1)).isoformat(),
        )

    def test_user_properties_survive_provider_auto_sync_updates(self):
        first_sync = self._sync()
        self.assertEqual(first_sync["status"], "ok")
        channel = Channel.objects.get(auto_created_by=self.account)

        unicode_properties = {
            "café": "Crème brûlée",
            "東京": "東京テレビ",
            "مرحبا": "שלום",
            "emoji": "📺🌍",
        }
        payload = {"id": channel.id, "custom_properties": unicode_properties}
        response = self.client.patch(
            f"/api/channels/channels/{channel.id}/", payload, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.stream.name = "Provider channel updated"
        self.stream.tvg_id = "provider.updated"
        self.stream.save(update_fields=["name", "tvg_id", "updated_at"])
        second_sync = self._sync()

        self.assertEqual(second_sync["status"], "ok")
        channel.refresh_from_db()
        self.assertEqual(channel.name, "Provider channel updated")
        self.assertEqual(channel.tvg_id, "provider.updated")
        self.assertEqual(channel.custom_properties, unicode_properties)
