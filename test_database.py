import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from database import CafeDatabase


class CafeDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = CafeDatabase(Path(self.temp_dir.name) / "test.sqlite3")
        self.cafe_id = self.database.add_cafe(
            "Central Cafe", "Main Street", 41.3111, 69.2797, "Coffee; tea"
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def save_profile(self, user_id: int, **values: Any) -> None:
        profile: dict[str, Any] = {
            "full_name": f"User {user_id}",
            "photo_file_id": f"photo-{user_id}",
            "age": 25,
            "gender": "prefer_not_to_say",
            "about": "Meetup attendee",
            "interests": "Coffee, Books",
            "username": None,
        }
        profile.update(values)
        self.database.save_user_profile(user_id=user_id, **profile)

    def test_manager_updates_occupancy_and_cafe_rating(self) -> None:
        self.database.add_manager(7)
        self.assertTrue(self.database.is_manager(7))
        self.assertTrue(self.database.set_occupancy(self.cafe_id, "busy"))
        self.assertTrue(self.database.save_rating(self.cafe_id, 42, 5, "Lovely place"))
        cafe = self.database.get_cafe(self.cafe_id)
        self.assertEqual(cafe["occupancy"], "busy")
        self.assertEqual(cafe["rating_count"], 1)
        self.assertEqual(cafe["average_rating"], 5.0)
        self.assertEqual(self.database.get_reviews(self.cafe_id)[0]["comment"], "Lovely place")

    def test_join_requests_require_approval_and_respect_capacity(self) -> None:
        self.save_profile(1)
        self.save_profile(2)
        self.save_profile(3)
        room_id = self.database.create_room(
            self.cafe_id, 1, datetime.now() + timedelta(days=1), 2
        )
        self.assertEqual(self.database.create_join_request(room_id, 1), "already_joined")
        self.assertEqual(self.database.create_join_request(room_id, 2), "pending")
        self.assertEqual(self.database.create_join_request(room_id, 2), "already_pending")
        self.assertEqual(self.database.create_join_request(room_id, 3), "pending")
        self.assertEqual(self.database.get_room(room_id)["member_count"], 1)

        requests = self.database.list_room_join_requests(room_id, 1)
        self.assertEqual(len(requests), 2)
        self.assertIsNone(self.database.list_room_join_requests(room_id, 99))
        self.assertEqual(
            self.database.approve_join_request(requests[0]["request_id"], 99),
            "forbidden",
        )
        self.assertEqual(
            self.database.approve_join_request(requests[0]["request_id"], 1),
            "approved",
        )
        self.assertEqual(
            self.database.get_join_request(requests[0]["request_id"], 1)["status"],
            "APPROVED",
        )
        self.assertEqual(self.database.get_room(room_id)["member_count"], 2)
        self.assertEqual(
            self.database.approve_join_request(requests[1]["request_id"], 1),
            "full",
        )
        self.assertEqual(
            self.database.reject_join_request(requests[1]["request_id"], 1),
            "rejected",
        )
        self.assertEqual(
            self.database.get_join_request(requests[1]["request_id"], 1)["status"],
            "REJECTED",
        )
        self.assertEqual(self.database.get_room(room_id)["member_count"], 2)

    def test_join_requests_require_a_completed_profile(self) -> None:
        room_id = self.database.create_room(
            self.cafe_id, 1, datetime.now() + timedelta(days=1), 3
        )
        self.assertEqual(self.database.create_join_request(room_id, 2), "profile_required")

    def test_membership_requires_approval_even_for_direct_database_inserts(self) -> None:
        self.save_profile(1)
        self.save_profile(2)
        room_id = self.database.create_room(
            self.cafe_id, 1, datetime.now() + timedelta(days=1), 3
        )

        def assert_direct_insert_is_rejected() -> None:
            connection = sqlite3.connect(self.database.path)
            try:
                connection.execute("PRAGMA foreign_keys = ON")
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(
                        "INSERT INTO room_members (room_id, user_id) VALUES (?, ?)",
                        (room_id, 2),
                    )
            finally:
                connection.close()

        assert_direct_insert_is_rejected()

        self.assertEqual(self.database.create_join_request(room_id, 2), "pending")
        assert_direct_insert_is_rejected()

        request = self.database.list_room_join_requests(room_id, 1)[0]
        self.assertEqual(
            self.database.approve_join_request(request["request_id"], 1),
            "approved",
        )
        self.assertEqual(self.database.get_room(room_id)["member_count"], 2)
        self.assertEqual(self.database.leave_room(room_id, 2), "left")
        assert_direct_insert_is_rejected()
        self.assertEqual(self.database.create_join_request(room_id, 2), "pending")
        rejoin_request_id = self.database.get_pending_join_request_id(room_id, 2)
        self.assertIsNotNone(rejoin_request_id)
        self.assertEqual(
            self.database.approve_join_request(rejoin_request_id, 1), "approved"
        )
        self.assertEqual(self.database.get_room(room_id)["member_count"], 2)

    def test_room_discovery_filters_rooms_and_tracks_session_history(self) -> None:
        user_id = 70
        self.save_profile(user_id)
        starts_at = datetime.now() + timedelta(days=1)
        own_room = self.database.create_room(self.cafe_id, user_id, starts_at, 3)
        full_room = self.database.create_room(self.cafe_id, 71, starts_at, 1)
        joined_room = self.database.create_room(self.cafe_id, 72, starts_at, 3)
        pending_room = self.database.create_room(self.cafe_id, 73, starts_at, 3)
        closed_room = self.database.create_room(self.cafe_id, 74, starts_at, 3)
        cancelled_room = self.database.create_room(self.cafe_id, 78, starts_at, 3)
        expired_room = self.database.create_room(
            self.cafe_id, 75, datetime.now() - timedelta(days=1), 3
        )
        first_available = self.database.create_room(
            self.cafe_id, 76, starts_at, 3, title="First available"
        )
        second_available = self.database.create_room(
            self.cafe_id, 77, starts_at + timedelta(minutes=1), 3, title="Second available"
        )

        self.assertEqual(self.database.create_join_request(joined_room, user_id), "pending")
        joined_request = self.database.list_room_join_requests(joined_room, 72)[0]
        self.assertEqual(
            self.database.approve_join_request(joined_request["request_id"], 72),
            "approved",
        )
        self.assertEqual(self.database.create_join_request(pending_room, user_id), "pending")
        self.assertEqual(self.database.set_room_status(closed_room, 74, "closed"), "updated")
        self.assertEqual(
            self.database.set_room_status(cancelled_room, 78, "cancelled"), "updated"
        )
        self.assertIsNotNone(own_room)
        self.assertIsNotNone(full_room)
        self.assertIsNotNone(expired_room)

        session_id = "discovery-session-a"
        available = self.database.list_discoverable_rooms(user_id, session_id)
        self.assertEqual(
            [room["id"] for room in available],
            [first_available, second_available],
        )
        self.assertEqual(available[0]["remaining_count"], 2)
        self.assertEqual(available[0]["processed_count"], 0)
        self.assertEqual(
            self.database.record_room_discovery_action(
                user_id, first_available, session_id, "VIEWED"
            ),
            "recorded",
        )
        self.assertEqual(
            self.database.record_room_discovery_action(
                user_id, first_available, session_id, "VIEWED"
            ),
            "already_seen",
        )
        self.assertEqual(
            self.database.record_room_discovery_action(
                user_id, first_available, session_id, "SKIPPED"
            ),
            "recorded",
        )

        next_rooms = self.database.list_discoverable_rooms(user_id, session_id)
        self.assertEqual([room["id"] for room in next_rooms], [second_available])
        self.assertEqual(next_rooms[0]["processed_count"], 1)
        self.assertEqual(next_rooms[0]["remaining_count"], 1)
        self.assertEqual(
            self.database.record_room_discovery_action(
                user_id, second_available, session_id, "VIEWED"
            ),
            "recorded",
        )
        self.assertEqual(
            self.database.create_join_request(second_available, user_id), "pending"
        )
        self.assertEqual(
            self.database.record_room_discovery_action(
                user_id, second_available, session_id, "JOIN_REQUESTED"
            ),
            "recorded",
        )
        self.assertEqual(self.database.list_discoverable_rooms(user_id, session_id), [])

        fresh_session = self.database.list_discoverable_rooms(user_id, "discovery-session-b")
        self.assertEqual([room["id"] for room in fresh_session], [first_available])

    def test_profiles_are_private_until_publicly_enabled(self) -> None:
        self.save_profile(1, gender="female", show_gender=False)
        self.assertEqual(
            self.database.get_user_profile(1)["share_room_contacts"], 0
        )
        self.assertIsNone(self.database.get_public_profile(1))
        self.assertTrue(self.database.update_profile_visibility(1, "is_public", True))
        self.assertTrue(self.database.update_profile_visibility(1, "show_gender", True))
        profile = self.database.get_public_profile(1)
        self.assertEqual(profile["gender"], "female")
        self.assertEqual(profile["age"], 25)
        self.assertNotIn("latitude", profile)
        self.save_profile(
            2,
            gender="prefer_not_to_say",
            is_public=True,
            show_gender=True,
        )
        self.assertIsNone(self.database.get_public_profile(2)["gender"])

    def test_room_member_access_and_contact_sharing_are_consent_gated(self) -> None:
        self.save_profile(1, full_name="Organizer", username="organizer")
        self.save_profile(2, full_name="Member", username="member")
        self.save_profile(3, full_name="Pending", username="pending")
        self.save_profile(4, full_name="Removed", username="removed")
        room_id = self.database.create_room(
            self.cafe_id, 1, datetime.now() + timedelta(days=1), 5
        )

        self.assertEqual(self.database.create_join_request(room_id, 2), "pending")
        approved_request = self.database.list_room_join_requests(room_id, 1)[0]
        self.assertEqual(
            self.database.approve_join_request(approved_request["request_id"], 1),
            "approved",
        )
        self.assertEqual(self.database.create_join_request(room_id, 3), "pending")
        pending_request = next(
            request
            for request in self.database.list_room_join_requests(room_id, 1)
            if request["requester_user_id"] == 3
        )

        self.assertTrue(self.database.can_view_room_members(room_id, 1))
        self.assertTrue(self.database.can_view_room_members(room_id, 2))
        self.assertFalse(self.database.can_view_room_members(room_id, 3))
        self.assertIsNone(self.database.list_room_members(room_id, 3))
        members = self.database.list_room_members(room_id, 2)
        member = next(row for row in members if row["user_id"] == 2)
        self.assertEqual(member["membership_status"], "APPROVED")
        self.assertEqual(member["full_name"], None)
        self.assertEqual(member["photo_file_id"], None)
        self.assertEqual(member["username"], None)

        self.database.update_profile_visibility(2, "share_room_contacts", True)
        self.database.update_profile_visibility(2, "show_username", False)
        member = next(
            row
            for row in self.database.list_room_members(room_id, 1)
            if row["user_id"] == 2
        )
        self.assertEqual(member["full_name"], "Member")
        self.assertEqual(member["photo_file_id"], "photo-2")
        self.assertIsNone(member["username"])
        self.database.update_profile_visibility(2, "show_username", True)
        member = next(
            row
            for row in self.database.list_room_members(room_id, 1)
            if row["user_id"] == 2
        )
        self.assertEqual(member["username"], "member")

        self.assertEqual(
            self.database.reject_join_request(pending_request["request_id"], 1),
            "rejected",
        )
        self.assertIsNone(self.database.list_room_members(room_id, 3))

        self.assertEqual(self.database.create_join_request(room_id, 4), "pending")
        removed_request = next(
            request
            for request in self.database.list_room_join_requests(room_id, 1)
            if request["requester_user_id"] == 4
        )
        self.assertEqual(
            self.database.approve_join_request(removed_request["request_id"], 1),
            "approved",
        )
        self.assertEqual(self.database.remove_room_member(room_id, 4, 2), "forbidden")
        self.assertEqual(self.database.remove_room_member(room_id, 1, 4), "removed")
        self.assertIsNone(self.database.list_room_members(room_id, 4))
        self.assertEqual(self.database.leave_room(room_id, 2), "left")
        self.assertIsNone(self.database.list_room_members(room_id, 2))
        self.assertEqual(
            self.database.get_join_request(approved_request["request_id"], 1)["status"],
            "APPROVED",
        )

    def test_room_contact_sharing_migration_defaults_existing_profiles_to_disabled(self) -> None:
        path = Path(self.temp_dir.name) / "old-profiles.sqlite3"
        connection = sqlite3.connect(path)
        connection.executescript(
            """
            CREATE TABLE user_profiles (
                user_id INTEGER PRIMARY KEY, full_name TEXT NOT NULL,
                photo_file_id TEXT NOT NULL, age INTEGER NOT NULL,
                gender TEXT NOT NULL, about TEXT NOT NULL, interests TEXT NOT NULL,
                username TEXT, is_public INTEGER NOT NULL DEFAULT 0,
                show_age INTEGER NOT NULL DEFAULT 1, show_gender INTEGER NOT NULL DEFAULT 0,
                show_about INTEGER NOT NULL DEFAULT 1, show_interests INTEGER NOT NULL DEFAULT 1,
                show_username INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO user_profiles (
                user_id, full_name, photo_file_id, age, gender, about, interests,
                created_at, updated_at
            ) VALUES (901, 'Existing User', 'existing-photo', 30, 'other', '', '',
                '2025-01-01T00:00:00', '2025-01-01T00:00:00');
            """
        )
        connection.commit()
        connection.close()

        migrated = CafeDatabase(path)
        profile = migrated.get_user_profile(901)
        self.assertEqual(profile["full_name"], "Existing User")
        self.assertEqual(profile["share_room_contacts"], 0)

    def test_room_owner_controls_edit_chat_and_closure_without_deleting_members(self) -> None:
        self.save_profile(1)
        self.save_profile(2)
        self.save_profile(3)
        room_id = self.database.create_room(
            self.cafe_id, 1, datetime.now() + timedelta(days=1), 4, title="Coffee meetup"
        )
        self.assertEqual(self.database.update_room(room_id, 2, "title", "Hijack"), "forbidden")
        self.assertEqual(self.database.update_room(room_id, 1, "title", "Book club"), "updated")
        self.assertEqual(self.database.set_room_chat(room_id, 2, -100123), "forbidden")
        self.assertEqual(self.database.set_room_chat(room_id, 1, -100123), "connected")
        self.assertEqual(self.database.create_join_request(room_id, 2), "pending")
        request = self.database.list_room_join_requests(room_id, 1)[0]
        self.assertEqual(
            self.database.approve_join_request(request["request_id"], 1), "approved"
        )
        self.assertEqual(self.database.create_join_request(room_id, 3), "pending")
        pending_request = self.database.list_room_join_requests(room_id, 1)[0]

        self.assertEqual(self.database.set_room_status(room_id, 1, "closed"), "updated")
        room = self.database.get_room(room_id)
        self.assertEqual(room["display_status"], "closed")
        self.assertEqual(room["title"], "Book club")
        self.assertEqual(room["telegram_chat_id"], -100123)
        self.assertEqual(room["member_count"], 2)
        self.assertEqual(
            self.database.get_join_request(pending_request["request_id"], 1)["status"],
            "CANCELLED",
        )
        self.assertEqual(self.database.set_room_status(room_id, 2, "cancelled"), "forbidden")

    def test_migration_preserves_existing_cafe_room_member_and_reservation_rows(self) -> None:
        path = Path(self.temp_dir.name) / "legacy.sqlite3"
        connection = sqlite3.connect(path)
        connection.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE cafes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                address TEXT NOT NULL, latitude REAL NOT NULL, longitude REAL NOT NULL,
                menu TEXT NOT NULL, photo_url TEXT, occupancy TEXT,
                occupancy_updated_at TEXT, active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE managers (user_id INTEGER PRIMARY KEY);
            CREATE TABLE reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cafe_id INTEGER NOT NULL REFERENCES cafes(id), user_id INTEGER NOT NULL,
                rating INTEGER CHECK (rating BETWEEN 1 AND 5), comment TEXT,
                updated_at TEXT NOT NULL, UNIQUE (cafe_id, user_id)
            );
            CREATE TABLE rooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cafe_id INTEGER NOT NULL REFERENCES cafes(id), creator_id INTEGER NOT NULL,
                starts_at TEXT NOT NULL, capacity INTEGER NOT NULL CHECK (capacity > 0),
                note TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open'
            );
            CREATE TABLE room_members (
                room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL, PRIMARY KEY (room_id, user_id)
            );
            CREATE TABLE reservations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cafe_id INTEGER NOT NULL REFERENCES cafes(id), user_id INTEGER NOT NULL,
                starts_at TEXT NOT NULL, party_size INTEGER NOT NULL CHECK (party_size > 0),
                note TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'approved', 'declined')),
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, manager_id INTEGER
            );
            INSERT INTO cafes (id, name, address, latitude, longitude, menu)
                VALUES (41, 'Preserved Cafe', 'Old address', 41.0, 69.0, 'Tea');
            INSERT INTO rooms (id, cafe_id, creator_id, starts_at, capacity, note, status)
                VALUES (52, 41, 101, '2099-01-01T12:00', 3, 'Legacy description', 'open');
            INSERT INTO room_members (room_id, user_id) VALUES (52, 101), (52, 202);
            INSERT INTO reservations
                (id, cafe_id, user_id, starts_at, party_size, status, created_at, updated_at)
                VALUES (63, 41, 202, '2099-01-01T12:00', 2, 'approved',
                    '2025-01-01T00:00', '2025-01-01T00:00');
            """
        )
        connection.commit()
        connection.close()

        migrated = CafeDatabase(path)

        self.assertEqual(migrated.get_cafe(41)["name"], "Preserved Cafe")
        room = migrated.get_room(52)
        self.assertEqual(room["creator_id"], 101)
        self.assertEqual(room["capacity"], 3)
        self.assertEqual(room["note"], "Legacy description")
        self.assertEqual(room["title"], "")
        self.assertEqual(room["member_count"], 2)
        self.assertEqual(migrated.get_reservation(63)["status"], "approved")

    def test_rooms_can_be_filtered_by_cafe_and_loaded_by_id(self) -> None:
        second_cafe_id = self.database.add_cafe(
            "Second Cafe", "Other Street", 42.0, 70.0, "Tea"
        )
        starts_at = datetime.now() + timedelta(days=1)
        first_room_id = self.database.create_room(self.cafe_id, 1, starts_at, 3)
        full_room_id = self.database.create_room(self.cafe_id, 2, starts_at, 1)
        self.database.create_room(second_cafe_id, 2, starts_at, 4)
        expired_room_id = self.database.create_room(
            self.cafe_id, 3, datetime.now() - timedelta(days=1), 2
        )

        cafe_rooms = self.database.list_rooms(self.cafe_id)

        self.assertEqual([room["id"] for room in cafe_rooms], [first_room_id])
        self.assertNotIn(full_room_id, [room["id"] for room in cafe_rooms])
        self.assertEqual(self.database.get_room(first_room_id)["cafe_name"], "Central Cafe")
        self.assertEqual(self.database.get_room(first_room_id)["display_status"], "open")
        self.assertEqual(self.database.get_room(expired_room_id)["display_status"], "closed")

    def test_nearby_cafes_are_sorted_by_distance(self) -> None:
        farther_id = self.database.add_cafe(
            "Far Cafe", "Other Street", 42.0, 70.0, "Coffee"
        )
        nearby = self.database.nearby_cafes(41.3111, 69.2797)
        self.assertEqual([cafe["id"] for cafe in nearby], [self.cafe_id, farther_id])

    def test_reservation_requires_manager_decision(self) -> None:
        reservation_id = self.database.create_reservation(
            self.cafe_id, 42, datetime.now() + timedelta(days=1), 3, "Window seat"
        )
        self.assertEqual(len(self.database.list_pending_reservations()), 1)
        self.assertEqual(
            self.database.respond_to_reservation(reservation_id, 99, "approved"),
            "forbidden",
        )
        self.database.add_manager(7)
        self.assertEqual(
            self.database.respond_to_reservation(reservation_id, 7, "approved"),
            "updated",
        )
        self.assertEqual(self.database.get_reservation(reservation_id)["status"], "approved")
        self.assertEqual(
            self.database.respond_to_reservation(reservation_id, 7, "declined"),
            "already_decided",
        )
        self.assertEqual(self.database.list_pending_reservations(), [])


if __name__ == "__main__":
    unittest.main()
