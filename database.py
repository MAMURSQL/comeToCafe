from __future__ import annotations

import math
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator


class CafeDatabase:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS cafes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    address TEXT NOT NULL,
                    latitude REAL NOT NULL,
                    longitude REAL NOT NULL,
                    menu TEXT NOT NULL,
                    photo_url TEXT,
                    occupancy TEXT,
                    occupancy_updated_at TEXT,
                    active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS managers (
                    user_id INTEGER PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS reviews (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cafe_id INTEGER NOT NULL REFERENCES cafes(id),
                    user_id INTEGER NOT NULL,
                    rating INTEGER CHECK (rating BETWEEN 1 AND 5),
                    comment TEXT,
                    updated_at TEXT NOT NULL,
                    UNIQUE (cafe_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS rooms (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cafe_id INTEGER NOT NULL REFERENCES cafes(id),
                    creator_id INTEGER NOT NULL,
                    starts_at TEXT NOT NULL,
                    capacity INTEGER NOT NULL CHECK (capacity > 0),
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'open',
                    title TEXT NOT NULL DEFAULT '',
                    telegram_chat_id INTEGER
                );
                CREATE TABLE IF NOT EXISTS room_members (
                    room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL,
                    PRIMARY KEY (room_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS reservations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cafe_id INTEGER NOT NULL REFERENCES cafes(id),
                    user_id INTEGER NOT NULL,
                    starts_at TEXT NOT NULL,
                    party_size INTEGER NOT NULL CHECK (party_size > 0),
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'approved', 'declined')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    manager_id INTEGER
                );
                """
            )
            cafe_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(cafes)").fetchall()
            }
            if "photo_url" not in cafe_columns:
                connection.execute("ALTER TABLE cafes ADD COLUMN photo_url TEXT")
            room_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(rooms)").fetchall()
            }
            if "title" not in room_columns:
                connection.execute(
                    "ALTER TABLE rooms ADD COLUMN title TEXT NOT NULL DEFAULT ''"
                )
            if "telegram_chat_id" not in room_columns:
                connection.execute("ALTER TABLE rooms ADD COLUMN telegram_chat_id INTEGER")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_profiles (
                    user_id INTEGER PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    photo_file_id TEXT NOT NULL,
                    age INTEGER NOT NULL CHECK (age BETWEEN 1 AND 120),
                    gender TEXT NOT NULL CHECK (
                        gender IN ('male', 'female', 'other', 'prefer_not_to_say')
                    ),
                    about TEXT NOT NULL,
                    interests TEXT NOT NULL,
                    username TEXT,
                    is_public INTEGER NOT NULL DEFAULT 0 CHECK (is_public IN (0, 1)),
                    show_age INTEGER NOT NULL DEFAULT 1 CHECK (show_age IN (0, 1)),
                    show_gender INTEGER NOT NULL DEFAULT 0 CHECK (show_gender IN (0, 1)),
                    show_about INTEGER NOT NULL DEFAULT 1 CHECK (show_about IN (0, 1)),
                    show_interests INTEGER NOT NULL DEFAULT 1 CHECK (show_interests IN (0, 1)),
                    show_username INTEGER NOT NULL DEFAULT 1 CHECK (show_username IN (0, 1)),
                    share_room_contacts INTEGER NOT NULL DEFAULT 0
                        CHECK (share_room_contacts IN (0, 1)),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS join_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE RESTRICT,
                    requester_user_id INTEGER NOT NULL
                        REFERENCES user_profiles(user_id) ON DELETE RESTRICT,
                    status TEXT NOT NULL DEFAULT 'PENDING'
                        CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'CANCELLED')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    revoked_at TEXT
                );
                CREATE TABLE IF NOT EXISTS room_discovery_history (
                    user_id INTEGER NOT NULL,
                    room_id INTEGER NOT NULL REFERENCES rooms(id) ON DELETE RESTRICT,
                    discovery_session_id TEXT NOT NULL,
                    action TEXT NOT NULL
                        CHECK (action IN ('VIEWED', 'SKIPPED', 'JOIN_REQUESTED')),
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, room_id, discovery_session_id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_pending_join_request_per_user_room
                    ON join_requests (room_id, requester_user_id)
                    WHERE status = 'PENDING';
                CREATE INDEX IF NOT EXISTS join_requests_room_status
                    ON join_requests (room_id, status);
                CREATE INDEX IF NOT EXISTS room_discovery_user_session
                    ON room_discovery_history (user_id, discovery_session_id, action);
                CREATE INDEX IF NOT EXISTS room_members_user
                    ON room_members (user_id, room_id);
                CREATE UNIQUE INDEX IF NOT EXISTS one_room_per_telegram_chat
                    ON rooms (telegram_chat_id)
                    WHERE telegram_chat_id IS NOT NULL;
                """
            )
            profile_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(user_profiles)"
                ).fetchall()
            }
            if "show_username" not in profile_columns:
                connection.execute(
                    "ALTER TABLE user_profiles ADD COLUMN show_username "
                    "INTEGER NOT NULL DEFAULT 1 CHECK (show_username IN (0, 1))"
                )
            if "share_room_contacts" not in profile_columns:
                connection.execute(
                    "ALTER TABLE user_profiles ADD COLUMN share_room_contacts "
                    "INTEGER NOT NULL DEFAULT 0 CHECK (share_room_contacts IN (0, 1))"
                )
            join_request_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(join_requests)"
                ).fetchall()
            }
            if "revoked_at" not in join_request_columns:
                connection.execute("ALTER TABLE join_requests ADD COLUMN revoked_at TEXT")
            connection.execute(
                """
                UPDATE join_requests SET revoked_at = COALESCE(updated_at, created_at)
                WHERE status = 'APPROVED' AND revoked_at IS NULL
                    AND NOT EXISTS (
                        SELECT 1 FROM room_members m
                        WHERE m.room_id = join_requests.room_id
                            AND m.user_id = join_requests.requester_user_id
                    )
                """
            )
            connection.executescript(
                """
                CREATE TRIGGER IF NOT EXISTS room_members_require_approval
                BEFORE INSERT ON room_members
                WHEN NEW.user_id != COALESCE(
                    (SELECT creator_id FROM rooms WHERE id = NEW.room_id), NEW.user_id
                )
                AND NOT EXISTS (
                    SELECT 1 FROM join_requests j
                    WHERE j.room_id = NEW.room_id
                        AND j.requester_user_id = NEW.user_id
                        AND j.status = 'APPROVED'
                        AND j.revoked_at IS NULL
                )
                BEGIN
                    SELECT RAISE(ABORT, 'room membership requires organizer approval');
                END;
                """
            )

    def add_manager(self, user_id: int) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO managers (user_id) VALUES (?)", (user_id,)
            )

    def is_manager(self, user_id: int) -> bool:
        with self._connect() as connection:
            return (
                connection.execute(
                    "SELECT 1 FROM managers WHERE user_id = ?", (user_id,)
                ).fetchone()
                is not None
            )

    def manager_ids(self) -> list[int]:
        with self._connect() as connection:
            rows = connection.execute("SELECT user_id FROM managers").fetchall()
            return [row["user_id"] for row in rows]

    def add_cafe(
        self,
        name: str,
        address: str,
        latitude: float,
        longitude: float,
        menu: str,
        photo_url: str = "",
    ) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO cafes (name, address, latitude, longitude, menu, photo_url)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (name, address, latitude, longitude, menu, photo_url or None),
            )
            return int(cursor.lastrowid)

    def get_cafe(self, cafe_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT c.*,
                    (SELECT AVG(rating) FROM reviews WHERE cafe_id = c.id) AS average_rating,
                    (SELECT COUNT(rating) FROM reviews WHERE cafe_id = c.id) AS rating_count
                FROM cafes c WHERE c.id = ? AND c.active = 1
                """,
                (cafe_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_cafes(self, query: str = "") -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT c.*,
                    (SELECT AVG(rating) FROM reviews WHERE cafe_id = c.id) AS average_rating,
                    (SELECT COUNT(rating) FROM reviews WHERE cafe_id = c.id) AS rating_count
                FROM cafes c
                WHERE c.active = 1 AND (? = '' OR c.name LIKE ? OR c.address LIKE ?)
                ORDER BY c.name COLLATE NOCASE
                """,
                (query, f"%{query}%", f"%{query}%"),
            ).fetchall()
            return [dict(row) for row in rows]

    def set_occupancy(self, cafe_id: int, status: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE cafes SET occupancy = ?, occupancy_updated_at = ?
                WHERE id = ? AND active = 1
                """,
                (status, datetime.now().astimezone().isoformat(timespec="minutes"), cafe_id),
            )
            return cursor.rowcount > 0

    def save_rating(
        self, cafe_id: int, user_id: int, rating: int, comment: str | None = None
    ) -> bool:
        with self._connect() as connection:
            if not self._cafe_exists(connection, cafe_id):
                return False
            connection.execute(
                """
                INSERT INTO reviews (cafe_id, user_id, rating, comment, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cafe_id, user_id) DO UPDATE SET
                    rating = excluded.rating,
                    comment = COALESCE(excluded.comment, reviews.comment),
                    updated_at = excluded.updated_at
                """,
                (cafe_id, user_id, rating, comment, datetime.now().isoformat(timespec="minutes")),
            )
            return True

    def save_comment(self, cafe_id: int, user_id: int, comment: str) -> bool:
        with self._connect() as connection:
            if not self._cafe_exists(connection, cafe_id):
                return False
            connection.execute(
                """
                INSERT INTO reviews (cafe_id, user_id, comment, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(cafe_id, user_id) DO UPDATE SET
                    comment = excluded.comment, updated_at = excluded.updated_at
                """,
                (cafe_id, user_id, comment, datetime.now().isoformat(timespec="minutes")),
            )
            return True

    def get_reviews(self, cafe_id: int, limit: int = 5) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT user_id, rating, comment, updated_at FROM reviews
                WHERE cafe_id = ? AND (rating IS NOT NULL OR comment IS NOT NULL)
                ORDER BY updated_at DESC LIMIT ?
                """,
                (cafe_id, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def create_room(
        self,
        cafe_id: int,
        creator_id: int,
        starts_at: datetime,
        capacity: int,
        note: str = "",
        title: str = "",
    ) -> int | None:
        with self._connect() as connection:
            if not self._cafe_exists(connection, cafe_id):
                return None
            cursor = connection.execute(
                """
                INSERT INTO rooms (cafe_id, creator_id, starts_at, capacity, note, title)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    cafe_id,
                    creator_id,
                    starts_at.isoformat(timespec="minutes"),
                    capacity,
                    note,
                    title,
                ),
            )
            room_id = int(cursor.lastrowid)
            connection.execute(
                "INSERT INTO room_members (room_id, user_id) VALUES (?, ?)",
                (room_id, creator_id),
            )
            return room_id

    def list_rooms(self, cafe_id: int | None = None) -> list[dict[str, Any]]:
        now = datetime.now().isoformat(timespec="minutes")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT r.*, c.name AS cafe_name, c.address AS cafe_address,
                    (SELECT COUNT(*) FROM room_members m WHERE m.room_id = r.id) AS member_count,
                    (SELECT COUNT(*) FROM join_requests j
                        WHERE j.room_id = r.id AND j.status = 'PENDING') AS pending_count
                FROM rooms r JOIN cafes c ON c.id = r.cafe_id
                WHERE r.status = 'open' AND r.starts_at >= ? AND c.active = 1
                    AND (SELECT COUNT(*) FROM room_members m WHERE m.room_id = r.id)
                        < r.capacity
                    AND (? IS NULL OR r.cafe_id = ?)
                ORDER BY r.starts_at
                """,
                (now, cafe_id, cafe_id),
            ).fetchall()
            return [dict(row) for row in rows]

    def list_discoverable_rooms(
        self, user_id: int, discovery_session_id: str
    ) -> list[dict[str, Any]]:
        now = datetime.now().isoformat(timespec="minutes")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT r.*, c.name AS cafe_name, c.address AS cafe_address,
                    (SELECT COUNT(*) FROM room_members m WHERE m.room_id = r.id) AS member_count,
                    (SELECT COUNT(*) FROM join_requests j
                        WHERE j.room_id = r.id AND j.status = 'PENDING') AS pending_count,
                    (SELECT COUNT(*) FROM room_discovery_history h
                        WHERE h.user_id = ? AND h.discovery_session_id = ?
                            AND h.action IN ('SKIPPED', 'JOIN_REQUESTED')) AS processed_count,
                    COUNT(*) OVER () AS remaining_count
                FROM rooms r JOIN cafes c ON c.id = r.cafe_id
                WHERE r.status = 'open' AND r.starts_at >= ? AND c.active = 1
                    AND r.creator_id != ?
                    AND (SELECT COUNT(*) FROM room_members m WHERE m.room_id = r.id)
                        < r.capacity
                    AND NOT EXISTS (
                        SELECT 1 FROM room_members m
                        WHERE m.room_id = r.id AND m.user_id = ?
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM join_requests j
                        WHERE j.room_id = r.id AND j.requester_user_id = ?
                            AND j.status = 'PENDING'
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM room_discovery_history h
                        WHERE h.user_id = ? AND h.room_id = r.id
                            AND h.discovery_session_id = ?
                    )
                ORDER BY r.starts_at, r.id
                """,
                (
                    user_id,
                    discovery_session_id,
                    now,
                    user_id,
                    user_id,
                    user_id,
                    user_id,
                    discovery_session_id,
                ),
            ).fetchall()
            return [dict(row) for row in rows]

    def record_room_discovery_action(
        self, user_id: int, room_id: int, discovery_session_id: str, action: str
    ) -> str:
        if action not in {"VIEWED", "SKIPPED", "JOIN_REQUESTED"}:
            raise ValueError("Unsupported room discovery action.")
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as connection:
            if action == "VIEWED":
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO room_discovery_history
                        (user_id, room_id, discovery_session_id, action, created_at)
                    VALUES (?, ?, ?, 'VIEWED', ?)
                    """,
                    (user_id, room_id, discovery_session_id, now),
                )
                return "recorded" if cursor.rowcount else "already_seen"
            cursor = connection.execute(
                """
                UPDATE room_discovery_history SET action = ?
                WHERE user_id = ? AND room_id = ? AND discovery_session_id = ?
                    AND action = 'VIEWED'
                """,
                (action, user_id, room_id, discovery_session_id),
            )
            if cursor.rowcount:
                return "recorded"
            row = connection.execute(
                """
                SELECT action FROM room_discovery_history
                WHERE user_id = ? AND room_id = ? AND discovery_session_id = ?
                """,
                (user_id, room_id, discovery_session_id),
            ).fetchone()
            return "missing" if row is None else "already_processed"

    def get_room(self, room_id: int) -> dict[str, Any] | None:
        now = datetime.now().isoformat(timespec="minutes")
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT r.*,
                    CASE WHEN r.status = 'open' AND r.starts_at < ?
                        THEN 'closed' ELSE r.status END AS display_status,
                    c.name AS cafe_name, c.address AS cafe_address,
                    (SELECT COUNT(*) FROM room_members m WHERE m.room_id = r.id) AS member_count,
                    (SELECT COUNT(*) FROM join_requests j
                        WHERE j.room_id = r.id AND j.status = 'PENDING') AS pending_count
                FROM rooms r JOIN cafes c ON c.id = r.cafe_id
                WHERE r.id = ?
                """,
                (now, room_id),
            ).fetchone()
            return dict(row) if row else None

    def join_room(self, room_id: int, user_id: int) -> str:
        return self.create_join_request(room_id, user_id)

    def get_user_profile(self, user_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_public_profile(self, user_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT user_id, full_name, photo_file_id,
                    CASE WHEN show_age = 1 THEN age END AS age,
                    CASE WHEN show_gender = 1 AND gender != 'prefer_not_to_say'
                        THEN gender END AS gender,
                    CASE WHEN show_about = 1 THEN about END AS about,
                    CASE WHEN show_interests = 1 THEN interests END AS interests,
                    CASE WHEN show_username = 1 THEN username END AS username
                FROM user_profiles
                WHERE user_id = ? AND is_public = 1
                """,
                (user_id,),
            ).fetchone()
            return dict(row) if row else None

    def save_user_profile(
        self,
        user_id: int,
        full_name: str,
        photo_file_id: str,
        age: int,
        gender: str,
        about: str,
        interests: str,
        username: str | None = None,
        is_public: bool = False,
        show_age: bool = True,
        show_gender: bool = False,
        show_about: bool = True,
        show_interests: bool = True,
        show_username: bool = True,
    ) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO user_profiles (
                    user_id, full_name, photo_file_id, age, gender, about, interests,
                    username, is_public, show_age, show_gender, show_about,
                    show_interests, show_username, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    full_name = excluded.full_name,
                    photo_file_id = excluded.photo_file_id,
                    age = excluded.age,
                    gender = excluded.gender,
                    about = excluded.about,
                    interests = excluded.interests,
                    username = excluded.username,
                    is_public = excluded.is_public,
                    show_age = excluded.show_age,
                    show_gender = excluded.show_gender,
                    show_about = excluded.show_about,
                    show_interests = excluded.show_interests,
                    show_username = excluded.show_username,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    full_name,
                    photo_file_id,
                    age,
                    gender,
                    about,
                    interests,
                    username,
                    int(is_public),
                    int(show_age),
                    int(show_gender),
                    int(show_about),
                    int(show_interests),
                    int(show_username),
                    now,
                    now,
                ),
            )

    def update_profile_field(self, user_id: int, field: str, value: Any) -> bool:
        if field not in {
            "full_name",
            "photo_file_id",
            "age",
            "gender",
            "about",
            "interests",
            "username",
        }:
            raise ValueError(f"Unsupported profile field: {field}")
        with self._connect() as connection:
            cursor = connection.execute(
                f"UPDATE user_profiles SET {field} = ?, updated_at = ? WHERE user_id = ?",
                (value, datetime.now().isoformat(timespec="seconds"), user_id),
            )
            return cursor.rowcount > 0

    def update_profile_visibility(self, user_id: int, field: str, visible: bool) -> bool:
        if field not in {
            "is_public",
            "show_age",
            "show_gender",
            "show_about",
            "show_interests",
            "show_username",
            "share_room_contacts",
        }:
            raise ValueError(f"Unsupported profile visibility field: {field}")
        with self._connect() as connection:
            cursor = connection.execute(
                f"UPDATE user_profiles SET {field} = ?, updated_at = ? WHERE user_id = ?",
                (int(visible), datetime.now().isoformat(timespec="seconds"), user_id),
            )
            return cursor.rowcount > 0

    def list_rooms_created_by(self, user_id: int) -> list[dict[str, Any]]:
        return self._list_rooms_for_user(
            "r.creator_id = ?", user_id
        )

    def list_rooms_joined_by(self, user_id: int) -> list[dict[str, Any]]:
        return self._list_rooms_for_user(
            "r.creator_id != ? AND EXISTS (SELECT 1 FROM room_members m "
            "WHERE m.room_id = r.id AND m.user_id = ?)",
            user_id,
            user_id,
        )

    def _list_rooms_for_user(self, condition: str, *values: int) -> list[dict[str, Any]]:
        now = datetime.now().isoformat(timespec="minutes")
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT r.*,
                    CASE WHEN r.status = 'open' AND r.starts_at < ?
                        THEN 'closed' ELSE r.status END AS display_status,
                    c.name AS cafe_name, c.address AS cafe_address,
                    (SELECT COUNT(*) FROM room_members m WHERE m.room_id = r.id) AS member_count,
                    (SELECT COUNT(*) FROM join_requests j
                        WHERE j.room_id = r.id AND j.status = 'PENDING') AS pending_count
                FROM rooms r JOIN cafes c ON c.id = r.cafe_id
                WHERE {condition}
                ORDER BY r.starts_at DESC
                """,
                (now, *values),
            ).fetchall()
            return [dict(row) for row in rows]

    def create_join_request(self, room_id: int, user_id: int) -> str:
        now = datetime.now().isoformat(timespec="minutes")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            room = connection.execute(
                """
                SELECT r.capacity, r.starts_at, r.status,
                    (SELECT COUNT(*) FROM room_members WHERE room_id = r.id) AS member_count
                FROM rooms r WHERE r.id = ?
                """,
                (room_id,),
            ).fetchone()
            if room is None:
                return "missing"
            if connection.execute(
                "SELECT 1 FROM user_profiles WHERE user_id = ?", (user_id,)
            ).fetchone() is None:
                return "profile_required"
            now_dt = datetime.now().isoformat(timespec="minutes")
            if room["status"] != "open" or room["starts_at"] < now_dt:
                return "closed"
            if connection.execute(
                "SELECT 1 FROM room_members WHERE room_id = ? AND user_id = ?",
                (room_id, user_id),
            ).fetchone():
                return "already_joined"
            if connection.execute(
                """
                SELECT 1 FROM join_requests
                WHERE room_id = ? AND requester_user_id = ? AND status = 'PENDING'
                """,
                (room_id, user_id),
            ).fetchone():
                return "already_pending"
            if room["member_count"] >= room["capacity"]:
                return "full"
            connection.execute(
                """
                INSERT INTO join_requests
                    (room_id, requester_user_id, status, created_at, updated_at)
                VALUES (?, ?, 'PENDING', ?, ?)
                """,
                (room_id, user_id, now, now),
            )
            return "pending"

    def list_room_join_requests(
        self, room_id: int, organizer_id: int
    ) -> list[dict[str, Any]] | None:
        with self._connect() as connection:
            if connection.execute(
                "SELECT 1 FROM rooms WHERE id = ? AND creator_id = ?",
                (room_id, organizer_id),
            ).fetchone() is None:
                return None
            rows = connection.execute(
                """
                SELECT j.id AS request_id, j.room_id, j.requester_user_id,
                    j.status, j.created_at, p.full_name, p.photo_file_id, p.age,
                    p.gender, p.about, p.interests, p.username, p.show_age,
                    p.show_gender, p.show_about, p.show_interests, p.show_username
                FROM join_requests j JOIN user_profiles p
                    ON p.user_id = j.requester_user_id
                WHERE j.room_id = ? AND j.status = 'PENDING'
                ORDER BY j.created_at
                """,
                (room_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_pending_join_request_id(self, room_id: int, user_id: int) -> int | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id FROM join_requests
                WHERE room_id = ? AND requester_user_id = ? AND status = 'PENDING'
                """,
                (room_id, user_id),
            ).fetchone()
            return int(row["id"]) if row else None

    def get_join_request(
        self, request_id: int, organizer_id: int
    ) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT j.id AS request_id, j.room_id, j.requester_user_id,
                    j.status, p.full_name, p.photo_file_id, p.age, p.gender,
                    p.about, p.interests, p.username, p.show_age, p.show_gender,
                    p.show_about, p.show_interests, p.show_username,
                    r.creator_id, r.telegram_chat_id,
                    r.cafe_id, r.starts_at, r.capacity, r.status AS room_status
                FROM join_requests j
                JOIN rooms r ON r.id = j.room_id
                JOIN user_profiles p ON p.user_id = j.requester_user_id
                WHERE j.id = ? AND r.creator_id = ?
                """,
                (request_id, organizer_id),
            ).fetchone()
            return dict(row) if row else None

    def approve_join_request(self, request_id: int, organizer_id: int) -> str:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT j.room_id, j.requester_user_id, j.status AS request_status,
                    r.creator_id, r.capacity, r.starts_at, r.status AS room_status,
                    (SELECT COUNT(*) FROM room_members m WHERE m.room_id = r.id) AS member_count
                FROM join_requests j JOIN rooms r ON r.id = j.room_id
                WHERE j.id = ?
                """,
                (request_id,),
            ).fetchone()
            if row is None:
                return "missing"
            if row["creator_id"] != organizer_id:
                return "forbidden"
            if row["request_status"] != "PENDING":
                return "already_decided"
            now = datetime.now().isoformat(timespec="minutes")
            if row["room_status"] != "open" or row["starts_at"] < now:
                return "closed"
            is_member = connection.execute(
                "SELECT 1 FROM room_members WHERE room_id = ? AND user_id = ?",
                (row["room_id"], row["requester_user_id"]),
            ).fetchone()
            if not is_member and row["member_count"] >= row["capacity"]:
                return "full"
            connection.execute(
                """
                UPDATE join_requests
                SET status = 'APPROVED', updated_at = ?, revoked_at = NULL
                WHERE id = ? AND status = 'PENDING'
                """,
                (now, request_id),
            )
            connection.execute(
                "INSERT OR IGNORE INTO room_members (room_id, user_id) VALUES (?, ?)",
                (row["room_id"], row["requester_user_id"]),
            )
            return "approved"

    def reject_join_request(self, request_id: int, organizer_id: int) -> str:
        now = datetime.now().isoformat(timespec="minutes")
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE join_requests SET status = 'REJECTED', updated_at = ?
                WHERE id = ? AND status = 'PENDING'
                    AND room_id IN (
                        SELECT id FROM rooms WHERE creator_id = ?
                    )
                """,
                (now, request_id, organizer_id),
            )
            if cursor.rowcount:
                return "rejected"
            row = connection.execute(
                """
                SELECT j.status, r.creator_id FROM join_requests j
                JOIN rooms r ON r.id = j.room_id WHERE j.id = ?
                """,
                (request_id,),
            ).fetchone()
            if row is None:
                return "missing"
            if row["creator_id"] != organizer_id:
                return "forbidden"
            return "already_decided"

    def cancel_join_request(self, request_id: int, user_id: int) -> str:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE join_requests SET status = 'CANCELLED', updated_at = ?
                WHERE id = ? AND requester_user_id = ? AND status = 'PENDING'
                """,
                (datetime.now().isoformat(timespec="minutes"), request_id, user_id),
            )
            if cursor.rowcount:
                return "cancelled"
            row = connection.execute(
                "SELECT requester_user_id FROM join_requests WHERE id = ?", (request_id,)
            ).fetchone()
            if row is None:
                return "missing"
            return "forbidden" if row["requester_user_id"] != user_id else "already_decided"

    def list_room_members(
        self, room_id: int, viewer_id: int
    ) -> list[dict[str, Any]] | None:
        with self._connect() as connection:
            if connection.execute(
                """
                SELECT 1 FROM rooms r
                WHERE r.id = ? AND (
                    r.creator_id = ? OR EXISTS (
                        SELECT 1 FROM room_members access
                        WHERE access.room_id = r.id AND access.user_id = ?
                    )
                )
                """,
                (room_id, viewer_id, viewer_id),
            ).fetchone() is None:
                return None
            rows = connection.execute(
                """
                SELECT m.user_id, r.creator_id,
                    CASE WHEN p.share_room_contacts = 1 THEN p.full_name END AS full_name,
                    CASE WHEN p.share_room_contacts = 1 THEN p.photo_file_id END
                        AS photo_file_id,
                    CASE WHEN p.share_room_contacts = 1 AND p.show_username = 1
                        THEN p.username END AS username,
                    CASE WHEN p.share_room_contacts = 1 THEN 1 ELSE 0 END
                        AS shared_contact_info,
                    CASE WHEN m.user_id = r.creator_id
                        THEN 'ORGANIZER' ELSE 'APPROVED' END AS membership_status
                FROM room_members m
                JOIN rooms r ON r.id = m.room_id
                LEFT JOIN user_profiles p ON p.user_id = m.user_id
                WHERE m.room_id = ?
                ORDER BY CASE WHEN m.user_id = r.creator_id THEN 0 ELSE 1 END,
                    COALESCE(p.full_name, '') COLLATE NOCASE, m.user_id
                """,
                (room_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def can_view_room_members(self, room_id: int, user_id: int) -> bool:
        with self._connect() as connection:
            return connection.execute(
                """
                SELECT 1 FROM rooms r
                WHERE r.id = ? AND (
                    r.creator_id = ? OR EXISTS (
                        SELECT 1 FROM room_members m
                        WHERE m.room_id = r.id AND m.user_id = ?
                    )
                )
                """,
                (room_id, user_id, user_id),
            ).fetchone() is not None

    def leave_room(self, room_id: int, user_id: int) -> str:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            room = connection.execute(
                "SELECT creator_id FROM rooms WHERE id = ?", (room_id,)
            ).fetchone()
            if room is None:
                return "missing"
            if room["creator_id"] == user_id:
                return "organizer"
            cursor = connection.execute(
                "DELETE FROM room_members WHERE room_id = ? AND user_id = ?",
                (room_id, user_id),
            )
            if cursor.rowcount:
                connection.execute(
                    """
                    UPDATE join_requests SET revoked_at = ?
                    WHERE room_id = ? AND requester_user_id = ?
                        AND status = 'APPROVED' AND revoked_at IS NULL
                    """,
                    (datetime.now().isoformat(timespec="seconds"), room_id, user_id),
                )
            return "left" if cursor.rowcount else "not_member"

    def remove_room_member(
        self, room_id: int, organizer_id: int, member_id: int
    ) -> str:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            room = connection.execute(
                "SELECT creator_id FROM rooms WHERE id = ?", (room_id,)
            ).fetchone()
            if room is None:
                return "missing"
            if room["creator_id"] != organizer_id:
                return "forbidden"
            if room["creator_id"] == member_id:
                return "organizer"
            cursor = connection.execute(
                "DELETE FROM room_members WHERE room_id = ? AND user_id = ?",
                (room_id, member_id),
            )
            if cursor.rowcount:
                connection.execute(
                    """
                    UPDATE join_requests SET revoked_at = ?
                    WHERE room_id = ? AND requester_user_id = ?
                        AND status = 'APPROVED' AND revoked_at IS NULL
                    """,
                    (
                        datetime.now().isoformat(timespec="seconds"),
                        room_id,
                        member_id,
                    ),
                )
            return "removed" if cursor.rowcount else "not_member"

    def update_room(
        self, room_id: int, creator_id: int, field: str, value: Any
    ) -> str:
        if field not in {"title", "starts_at", "capacity", "note"}:
            raise ValueError(f"Unsupported room field: {field}")
        with self._connect() as connection:
            room = connection.execute(
                """
                SELECT r.creator_id,
                    (SELECT COUNT(*) FROM room_members m WHERE m.room_id = r.id) AS member_count
                FROM rooms r WHERE r.id = ?
                """,
                (room_id,),
            ).fetchone()
            if room is None:
                return "missing"
            if room["creator_id"] != creator_id:
                return "forbidden"
            if field == "capacity" and int(value) < room["member_count"]:
                return "capacity_too_small"
            cursor = connection.execute(
                f"UPDATE rooms SET {field} = ? WHERE id = ? AND creator_id = ?",
                (value, room_id, creator_id),
            )
            return "updated" if cursor.rowcount else "missing"

    def set_room_chat(self, room_id: int, creator_id: int, chat_id: int) -> str:
        with self._connect() as connection:
            if connection.execute(
                "SELECT 1 FROM rooms WHERE id = ? AND creator_id = ?",
                (room_id, creator_id),
            ).fetchone() is None:
                exists = connection.execute(
                    "SELECT 1 FROM rooms WHERE id = ?", (room_id,)
                ).fetchone()
                return "forbidden" if exists else "missing"
            try:
                connection.execute(
                    "UPDATE rooms SET telegram_chat_id = ? WHERE id = ?",
                    (chat_id, room_id),
                )
            except sqlite3.IntegrityError:
                return "chat_in_use"
            return "connected"

    def set_room_status(self, room_id: int, creator_id: int, status: str) -> str:
        if status not in {"closed", "cancelled"}:
            raise ValueError("Room status must be closed or cancelled.")
        now = datetime.now().isoformat(timespec="minutes")
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE rooms SET status = ? WHERE id = ? AND creator_id = ? AND status = 'open'",
                (status, room_id, creator_id),
            )
            if cursor.rowcount == 0:
                row = connection.execute(
                    "SELECT creator_id FROM rooms WHERE id = ?", (room_id,)
                ).fetchone()
                if row is None:
                    return "missing"
                return "forbidden" if row["creator_id"] != creator_id else "already_closed"
            connection.execute(
                """
                UPDATE join_requests SET status = 'CANCELLED', updated_at = ?
                WHERE room_id = ? AND status = 'PENDING'
                """,
                (now, room_id),
            )
            return "updated"

    def create_reservation(
        self,
        cafe_id: int,
        user_id: int,
        starts_at: datetime,
        party_size: int,
        note: str = "",
    ) -> int | None:
        now = datetime.now().isoformat(timespec="minutes")
        with self._connect() as connection:
            if not self._cafe_exists(connection, cafe_id):
                return None
            cursor = connection.execute(
                """
                INSERT INTO reservations
                    (cafe_id, user_id, starts_at, party_size, note, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cafe_id,
                    user_id,
                    starts_at.isoformat(timespec="minutes"),
                    party_size,
                    note,
                    now,
                    now,
                ),
            )
            return int(cursor.lastrowid)

    def list_pending_reservations(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT r.*, c.name AS cafe_name, c.address AS cafe_address
                FROM reservations r JOIN cafes c ON c.id = r.cafe_id
                WHERE r.status = 'pending'
                ORDER BY r.starts_at
                """
            ).fetchall()
            return [dict(row) for row in rows]

    def list_user_reservations(self, user_id: int) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT r.*, c.name AS cafe_name, c.address AS cafe_address
                FROM reservations r JOIN cafes c ON c.id = r.cafe_id
                WHERE r.user_id = ?
                ORDER BY r.starts_at DESC LIMIT 20
                """,
                (user_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def respond_to_reservation(
        self, reservation_id: int, manager_id: int, decision: str
    ) -> str:
        if decision not in {"approved", "declined"}:
            raise ValueError("Decision must be approved or declined.")
        with self._connect() as connection:
            if connection.execute(
                "SELECT 1 FROM managers WHERE user_id = ?", (manager_id,)
            ).fetchone() is None:
                return "forbidden"
            cursor = connection.execute(
                """
                UPDATE reservations
                SET status = ?, manager_id = ?, updated_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (
                    decision,
                    manager_id,
                    datetime.now().isoformat(timespec="minutes"),
                    reservation_id,
                ),
            )
            if cursor.rowcount:
                return "updated"
            exists = connection.execute(
                "SELECT 1 FROM reservations WHERE id = ?", (reservation_id,)
            ).fetchone()
            return "already_decided" if exists else "missing"

    def get_reservation(self, reservation_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT r.*, c.name AS cafe_name, c.address AS cafe_address
                FROM reservations r JOIN cafes c ON c.id = r.cafe_id
                WHERE r.id = ?
                """,
                (reservation_id,),
            ).fetchone()
            return dict(row) if row else None

    def nearby_cafes(
        self, latitude: float, longitude: float, limit: int = 5
    ) -> list[dict[str, Any]]:
        cafes = self.list_cafes()
        for cafe in cafes:
            cafe["distance_km"] = self._distance_km(
                latitude, longitude, cafe["latitude"], cafe["longitude"]
            )
        return sorted(cafes, key=lambda cafe: cafe["distance_km"])[:limit]

    @staticmethod
    def _cafe_exists(connection: sqlite3.Connection, cafe_id: int) -> bool:
        return (
            connection.execute(
                "SELECT 1 FROM cafes WHERE id = ? AND active = 1", (cafe_id,)
            ).fetchone()
            is not None
        )

    @staticmethod
    def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        radius = 6371.0
        lat1, lat2 = math.radians(lat1), math.radians(lat2)
        dlat, dlon = lat2 - lat1, math.radians(lon2 - lon1)
        a = (
            math.sin(dlat / 2) ** 2
            + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        )
        return 2 * radius * math.asin(math.sqrt(a))
