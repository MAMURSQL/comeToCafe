import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from database import CafeDatabase

_BOT_TEST_DIRECTORY = tempfile.TemporaryDirectory()
_PREVIOUS_DATABASE_PATH = os.environ.get("CAFE_BOT_DB")
os.environ["CAFE_BOT_DB"] = str(Path(_BOT_TEST_DIRECTORY.name) / "bot-tests.sqlite3")

import bot

if _PREVIOUS_DATABASE_PATH is None:
    os.environ.pop("CAFE_BOT_DB", None)
else:
    os.environ["CAFE_BOT_DB"] = _PREVIOUS_DATABASE_PATH


class BotWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_sends_one_welcome_and_exact_four_button_keyboard(self) -> None:
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(effective_message=message)
        context = SimpleNamespace(user_data={})

        await bot.start(update, context)

        message.reply_text.assert_awaited_once()
        keyboard = message.reply_text.await_args.kwargs["reply_markup"].keyboard
        self.assertEqual(
            [[button.text for button in row] for row in keyboard],
            [
                ["Kafelar", "Uchrashuv xonalari"],
                ["Mening bronlarim", "Yordam"],
            ],
        )

    async def test_profile_registration_saves_required_fields(self) -> None:
        user = SimpleNamespace(id=445566, username="profile_test")
        context = SimpleNamespace(user_data={})
        prompt = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_message=prompt,
            effective_chat=SimpleNamespace(type="private"),
            effective_user=user,
            callback_query=None,
        )

        self.assertEqual(await bot.profile_start(update, context), bot.PROFILE_PHOTO)

        photo_message = SimpleNamespace(
            photo=[SimpleNamespace(file_id="profile-photo-id")],
            reply_text=AsyncMock(),
        )
        self.assertEqual(
            await bot.profile_photo_received(
                SimpleNamespace(effective_message=photo_message), context
            ),
            bot.PROFILE_NAME,
        )
        self.assertEqual(
            await bot.profile_name_received(
                SimpleNamespace(effective_message=SimpleNamespace(
                    text="Test User", reply_text=AsyncMock()
                )),
                context,
            ),
            bot.PROFILE_AGE,
        )
        self.assertEqual(
            await bot.profile_age_received(
                SimpleNamespace(effective_message=SimpleNamespace(
                    text="24", reply_text=AsyncMock()
                )),
                context,
            ),
            bot.PROFILE_GENDER,
        )
        gender_query = SimpleNamespace(
            data="profile_gender:female",
            from_user=user,
            message=SimpleNamespace(reply_text=AsyncMock()),
            answer=AsyncMock(),
        )
        self.assertEqual(
            await bot.profile_gender_selected(
                SimpleNamespace(callback_query=gender_query), context
            ),
            bot.PROFILE_ABOUT,
        )
        self.assertEqual(
            await bot.profile_about_received(
                SimpleNamespace(effective_message=SimpleNamespace(
                    text="Meetup fan", reply_text=AsyncMock()
                )),
                context,
            ),
            bot.PROFILE_INTERESTS,
        )
        interest_query = SimpleNamespace(
            data="profile_interest:coffee",
            message=SimpleNamespace(reply_text=AsyncMock()),
            edit_message_reply_markup=AsyncMock(),
            answer=AsyncMock(),
        )
        await bot.profile_interest_callback(
            SimpleNamespace(callback_query=interest_query), context
        )
        done_query = SimpleNamespace(
            data="profile_interest:done",
            message=SimpleNamespace(
                reply_text=AsyncMock(), reply_photo=AsyncMock()
            ),
            answer=AsyncMock(),
        )
        self.assertEqual(
            await bot.profile_interest_callback(
                SimpleNamespace(callback_query=done_query), context
            ),
            bot.PROFILE_CONFIRM,
        )
        confirm_query = SimpleNamespace(
            data="profile:confirm",
            from_user=user,
            message=SimpleNamespace(
                reply_text=AsyncMock(), reply_photo=AsyncMock()
            ),
            edit_message_text=AsyncMock(),
            answer=AsyncMock(),
        )
        self.assertEqual(
            await bot.profile_confirm_callback(
                SimpleNamespace(callback_query=confirm_query), context
            ),
            bot.ConversationHandler.END,
        )
        profile = bot.database.get_user_profile(user.id)
        self.assertEqual(profile["full_name"], "Test User")
        self.assertEqual(profile["photo_file_id"], "profile-photo-id")
        self.assertEqual(profile["age"], 24)
        self.assertEqual(profile["gender"], "female")
        self.assertEqual(profile["interests"], bot.INTEREST_OPTIONS["coffee"])
        self.assertEqual(profile["is_public"], 0)
        self.assertEqual(profile["show_gender"], 0)

    async def test_room_creation_is_gated_until_profile_is_complete(self) -> None:
        message = SimpleNamespace(reply_text=AsyncMock())
        update = SimpleNamespace(
            effective_message=message,
            effective_user=SimpleNamespace(id=781122),
        )

        result = await bot.new_room_start(update, SimpleNamespace(user_data={}))

        self.assertEqual(result, bot.ConversationHandler.END)
        message.reply_text.assert_awaited_once()
        self.assertIn("profilni to'ldiring", message.reply_text.await_args.args[0])

    async def test_room_listing_includes_approval_counts_and_back_navigation(self) -> None:
        message = SimpleNamespace(reply_text=AsyncMock())
        room = {
            "id": 4,
            "title": "Book club",
            "cafe_name": "Central Cafe",
            "cafe_address": "Main Street",
            "starts_at": "2099-05-10T18:00",
            "member_count": 2,
            "capacity": 5,
            "pending_count": 3,
            "display_status": "open",
            "status": "open",
            "note": "Bring a book",
        }

        await bot.send_rooms(
            SimpleNamespace(effective_message=message), [room]
        )

        message.reply_text.assert_awaited_once()
        text = message.reply_text.await_args.args[0]
        self.assertIn("2/5", text)
        self.assertIn("Kutilayotgan so'rovlar: 3", text)
        markup = message.reply_text.await_args.kwargs["reply_markup"]
        self.assertEqual(markup.inline_keyboard[-1][0].callback_data, "rooms:menu")

        full_message = SimpleNamespace(reply_text=AsyncMock())
        await bot.send_rooms(
            SimpleNamespace(effective_message=full_message),
            [{**room, "member_count": 5, "capacity": 5}],
        )
        full_message.reply_text.assert_awaited_once()
        self.assertIn(
            "Hozircha ochiq uchrashuv xonalari yo'q.",
            full_message.reply_text.await_args.args[0],
        )

    async def test_room_details_show_public_organizer_before_join_action(self) -> None:
        original_database = bot.database
        with tempfile.TemporaryDirectory() as folder:
            bot.database = CafeDatabase(Path(folder) / "organizer-profile.sqlite3")
            cafe_id = bot.database.add_cafe(
                "Profile Cafe", "Main Street", 41.0, 69.0, "Coffee"
            )
            owner_id, visitor_id = 980101, 980102
            bot.database.save_user_profile(
                user_id=owner_id,
                full_name="Organizer Name",
                photo_file_id="organizer-photo",
                age=32,
                gender="prefer_not_to_say",
                about="Hosts book meetups",
                interests="Kitoblar",
                username="organizer_name",
                is_public=True,
                show_age=True,
                show_about=True,
                show_interests=True,
                show_username=True,
            )
            room_id = bot.database.create_room(
                cafe_id, owner_id, datetime.now() + timedelta(days=1), 4
            )
            message = SimpleNamespace(
                chat=SimpleNamespace(type="private"),
                reply_photo=AsyncMock(),
                reply_text=AsyncMock(),
            )
            query = SimpleNamespace(
                data=f"room_view:{room_id}",
                from_user=SimpleNamespace(id=visitor_id),
                message=message,
                answer=AsyncMock(),
            )

            try:
                await bot.room_detail_callback(
                    SimpleNamespace(callback_query=query), SimpleNamespace()
                )
                message.reply_photo.assert_awaited_once()
                organizer_caption = message.reply_photo.await_args.kwargs["caption"]
                for value in (
                    "Organizer Name",
                    "@organizer_name",
                    "https://t.me/organizer_name",
                    "Yosh: 32",
                    "Hosts book meetups",
                    "Kitoblar",
                ):
                    self.assertIn(value, organizer_caption)
                room_markup = message.reply_text.await_args.kwargs["reply_markup"]
                buttons = [
                    button
                    for row in room_markup.inline_keyboard
                    for button in row
                ]
                self.assertIn(
                    "Tashkilotchi profilini ko'rish",
                    [button.text for button in buttons],
                )
                self.assertFalse(
                    any(button.text == "Qatnashchilar" for button in buttons)
                )
                self.assertTrue(
                    any(button.text == "Qo'shilish so'rovi" for button in buttons)
                )
                profile_query = SimpleNamespace(
                    data=f"room_profile:{owner_id}",
                    from_user=SimpleNamespace(id=visitor_id),
                    message=message,
                    answer=AsyncMock(),
                )
                await bot.public_profile_callback(
                    SimpleNamespace(callback_query=profile_query), SimpleNamespace()
                )
                self.assertIn(
                    "Organizer Name",
                    message.reply_photo.await_args.kwargs["caption"],
                )

                for field in ("show_age", "show_about", "show_interests", "show_username"):
                    bot.database.update_profile_visibility(owner_id, field, False)
                await bot.room_detail_callback(
                    SimpleNamespace(callback_query=query), SimpleNamespace()
                )
                private_fields_caption = message.reply_photo.await_args.kwargs["caption"]
                self.assertIn("Organizer Name", private_fields_caption)
                self.assertNotIn("@organizer_name", private_fields_caption)
                self.assertNotIn("Yosh:", private_fields_caption)
                self.assertNotIn("Hosts book meetups", private_fields_caption)
                self.assertNotIn("Kitoblar", private_fields_caption)
            finally:
                bot.database = original_database

    async def test_room_participants_are_visible_only_to_approved_members_and_respect_consent(self) -> None:
        original_database = bot.database
        with tempfile.TemporaryDirectory() as folder:
            bot.database = CafeDatabase(Path(folder) / "room-participants.sqlite3")
            cafe_id = bot.database.add_cafe(
                "Members Cafe", "Main Street", 41.0, 69.0, "Coffee"
            )
            owner_id, member_id, pending_id = 980201, 980202, 980203
            for user_id, name, username in (
                (owner_id, "Private Organizer", "private_owner"),
                (member_id, "Shared Member", "shared_member"),
                (pending_id, "Pending User", "pending_user"),
            ):
                bot.database.save_user_profile(
                    user_id=user_id,
                    full_name=name,
                    photo_file_id=f"photo-{user_id}",
                    age=30,
                    gender="prefer_not_to_say",
                    about="",
                    interests="",
                    username=username,
                )
            bot.database.update_profile_visibility(
                member_id, "share_room_contacts", True
            )
            room_id = bot.database.create_room(
                cafe_id, owner_id, datetime.now() + timedelta(days=1), 4
            )
            self.assertEqual(
                bot.database.create_join_request(room_id, member_id), "pending"
            )
            request = bot.database.list_room_join_requests(room_id, owner_id)[0]
            self.assertEqual(
                bot.database.approve_join_request(request["request_id"], owner_id),
                "approved",
            )
            self.assertEqual(
                bot.database.create_join_request(room_id, pending_id), "pending"
            )

            try:
                private_message = SimpleNamespace(
                    chat=SimpleNamespace(type="private"),
                    reply_text=AsyncMock(),
                    reply_photo=AsyncMock(),
                )
                member_query = SimpleNamespace(
                    data=f"room_members:{room_id}",
                    from_user=SimpleNamespace(id=member_id),
                    message=private_message,
                    answer=AsyncMock(),
                )
                await bot.room_members_callback(
                    SimpleNamespace(callback_query=member_query), SimpleNamespace()
                )
                self.assertEqual(private_message.reply_photo.await_count, 1)
                self.assertIn(
                    "Shared Member",
                    private_message.reply_photo.await_args.kwargs["caption"],
                )
                self.assertIn(
                    "https://t.me/shared_member",
                    private_message.reply_photo.await_args.kwargs["caption"],
                )
                text_messages = [
                    call.args[0]
                    for call in private_message.reply_text.await_args_list
                ]
                self.assertTrue(
                    any("Ma'lumot ulashilmagan" in text for text in text_messages)
                )
                self.assertFalse(
                    any("Private Organizer" in text for text in text_messages)
                )
                self.assertFalse(
                    any("private_owner" in text for text in text_messages)
                )
                footer_markup = private_message.reply_text.await_args_list[-1].kwargs[
                    "reply_markup"
                ]
                self.assertIn(
                    "room_member_leave",
                    footer_markup.inline_keyboard[0][1].callback_data,
                )

                unauthorized_message = SimpleNamespace(
                    chat=SimpleNamespace(type="private"),
                    reply_text=AsyncMock(),
                    reply_photo=AsyncMock(),
                )
                pending_query = SimpleNamespace(
                    data=f"room_members:{room_id}",
                    from_user=SimpleNamespace(id=pending_id),
                    message=unauthorized_message,
                    answer=AsyncMock(),
                )
                await bot.room_members_callback(
                    SimpleNamespace(callback_query=pending_query), SimpleNamespace()
                )
                unauthorized_message.reply_photo.assert_not_awaited()
                unauthorized_message.reply_text.assert_awaited_once()
                self.assertIn(
                    "faqat tashkilotchi",
                    unauthorized_message.reply_text.await_args.args[0].lower(),
                )

                remove_query = SimpleNamespace(
                    data=f"room_member_remove:{room_id}:{member_id}",
                    from_user=SimpleNamespace(id=owner_id),
                    message=SimpleNamespace(photo=[SimpleNamespace()]),
                    answer=AsyncMock(),
                    edit_message_caption=AsyncMock(),
                )
                context = SimpleNamespace(
                    bot=SimpleNamespace(send_message=AsyncMock())
                )
                await bot.room_member_remove_callback(
                    SimpleNamespace(callback_query=remove_query), context
                )
                self.assertFalse(
                    bot.database.can_view_room_members(room_id, member_id)
                )
                context.bot.send_message.assert_awaited_once_with(
                    chat_id=member_id,
                    text=(
                        "Siz xonadan chiqarildingiz. Qatnashchilar ro'yxatiga "
                        "kirish huquqingiz bekor qilindi."
                    ),
                )

                pending_request = bot.database.get_pending_join_request_id(
                    room_id, pending_id
                )
                self.assertIsNotNone(pending_request)
                self.assertEqual(
                    bot.database.approve_join_request(pending_request, owner_id),
                    "approved",
                )
                leave_query = SimpleNamespace(
                    data=f"room_member_leave:{room_id}",
                    from_user=SimpleNamespace(id=pending_id),
                    answer=AsyncMock(),
                    edit_message_text=AsyncMock(),
                )
                await bot.room_member_leave_callback(
                    SimpleNamespace(callback_query=leave_query), SimpleNamespace()
                )
                self.assertFalse(
                    bot.database.can_view_room_members(room_id, pending_id)
                )
            finally:
                bot.database = original_database

    async def test_room_contact_sharing_requires_explicit_confirmation(self) -> None:
        original_database = bot.database
        with tempfile.TemporaryDirectory() as folder:
            bot.database = CafeDatabase(Path(folder) / "sharing-consent.sqlite3")
            user_id = 980301
            bot.database.save_user_profile(
                user_id=user_id,
                full_name="Consent User",
                photo_file_id="consent-photo",
                age=29,
                gender="prefer_not_to_say",
                about="",
                interests="",
            )
            message = SimpleNamespace(
                chat=SimpleNamespace(type="private", id=user_id),
                edit_message_text=AsyncMock(),
                reply_text=AsyncMock(),
            )
            toggle_query = SimpleNamespace(
                data="profile:toggle:share_room_contacts",
                from_user=SimpleNamespace(id=user_id),
                message=message,
                answer=AsyncMock(),
                edit_message_text=AsyncMock(),
            )

            try:
                await bot.profile_action_callback(
                    SimpleNamespace(callback_query=toggle_query),
                    SimpleNamespace(user_data={}),
                )
                self.assertEqual(
                    bot.database.get_user_profile(user_id)["share_room_contacts"], 0
                )
                prompt = toggle_query.edit_message_text.await_args.args[0]
                self.assertIn("Telefon raqamingiz", prompt)
                self.assertIn("Davom etasizmi?", prompt)
                cancel_query = SimpleNamespace(
                    data="profile_share:cancel",
                    from_user=SimpleNamespace(id=user_id),
                    message=message,
                    answer=AsyncMock(),
                    edit_message_text=AsyncMock(),
                )
                await bot.profile_share_callback(
                    SimpleNamespace(callback_query=cancel_query),
                    SimpleNamespace(user_data={}),
                )
                self.assertEqual(
                    bot.database.get_user_profile(user_id)["share_room_contacts"], 0
                )

                confirm_query = SimpleNamespace(
                    data="profile_share:enable",
                    from_user=SimpleNamespace(id=user_id),
                    message=message,
                    answer=AsyncMock(),
                    edit_message_text=AsyncMock(),
                )
                await bot.profile_share_callback(
                    SimpleNamespace(callback_query=confirm_query),
                    SimpleNamespace(user_data={}),
                )
                self.assertEqual(
                    bot.database.get_user_profile(user_id)["share_room_contacts"], 1
                )
            finally:
                bot.database = original_database

    async def test_full_room_detail_and_stale_join_button_do_not_allow_joining(self) -> None:
        original_database = bot.database
        with tempfile.TemporaryDirectory() as folder:
            bot.database = CafeDatabase(Path(folder) / "full-room.sqlite3")
            cafe_id = bot.database.add_cafe(
                "Full Cafe", "Main Street", 41.0, 69.0, "Coffee"
            )
            owner_id, user_id = 990001, 990002
            room_id = bot.database.create_room(
                cafe_id, owner_id, datetime.now() + timedelta(days=1), 1
            )
            detail_message = SimpleNamespace(
                chat=SimpleNamespace(type="private"),
            )
            detail_query = SimpleNamespace(
                data=f"room_view:{room_id}",
                from_user=SimpleNamespace(id=user_id),
                message=detail_message,
                answer=AsyncMock(),
                edit_message_text=AsyncMock(),
            )

            try:
                await bot.room_detail_callback(
                    SimpleNamespace(callback_query=detail_query), SimpleNamespace()
                )
                detail_query.edit_message_text.assert_awaited_once_with(
                    "Bu xona to'lgan va yangi qatnashchilar uchun yopiq."
                )

                join_query = SimpleNamespace(
                    data=f"room_join:{room_id}",
                    from_user=SimpleNamespace(id=user_id),
                    answer=AsyncMock(),
                    edit_message_reply_markup=AsyncMock(),
                )
                await bot.join_room_callback(
                    SimpleNamespace(callback_query=join_query), SimpleNamespace()
                )
                join_query.answer.assert_awaited_once_with(
                    "Xona to'lgan, qo'shilish yopildi.", show_alert=True
                )
                join_query.edit_message_reply_markup.assert_awaited_once()
                self.assertIsNone(
                    bot.database.get_pending_join_request_id(room_id, user_id)
                )
            finally:
                bot.database = original_database

    async def test_one_by_one_discovery_skip_join_empty_and_restart(self) -> None:
        original_database = bot.database
        with tempfile.TemporaryDirectory() as folder:
            bot.database = CafeDatabase(Path(folder) / "discovery.sqlite3")
            applicant_id, first_owner_id, second_owner_id = 980001, 980002, 980003
            cafe_id = bot.database.add_cafe(
                "Discovery Cafe", "Main Street", 41.0, 69.0, "Coffee"
            )
            for user_id in (applicant_id, first_owner_id, second_owner_id):
                bot.database.save_user_profile(
                    user_id=user_id,
                    full_name=f"User {user_id}",
                    photo_file_id=f"photo-{user_id}",
                    age=25,
                    gender="prefer_not_to_say",
                    about="",
                    interests="Kofe va kafelar",
                )
            starts_at = datetime.now() + timedelta(days=1)
            first_room_id = bot.database.create_room(
                cafe_id, first_owner_id, starts_at, 3, title="First room"
            )
            second_room_id = bot.database.create_room(
                cafe_id,
                second_owner_id,
                starts_at + timedelta(minutes=1),
                3,
                title="Second room",
            )
            message = SimpleNamespace(
                edit_text=AsyncMock(), reply_text=AsyncMock()
            )
            context = SimpleNamespace(
                user_data={},
                bot=SimpleNamespace(send_photo=AsyncMock()),
            )
            menu_query = SimpleNamespace(
                data="rooms:all",
                from_user=SimpleNamespace(id=applicant_id),
                message=message,
                answer=AsyncMock(),
            )

            try:
                await bot.rooms_menu_callback(
                    SimpleNamespace(callback_query=menu_query), context
                )
                first_card = message.edit_text.await_args.args[0]
                first_markup = message.edit_text.await_args.kwargs["reply_markup"]
                self.assertIn("1 / 2", first_card)
                self.assertIn("First room", first_card)
                self.assertNotIn("Second room", first_card)
                self.assertEqual(
                    [button.text for button in first_markup.inline_keyboard[0]],
                    ["Qo‘shilish", "Keyingisi"],
                )

                session_id = context.user_data["room_discovery_session_id"]
                skip_query = SimpleNamespace(
                    data=f"rd:skip:{session_id}:{first_room_id}",
                    from_user=SimpleNamespace(id=applicant_id),
                    message=message,
                    answer=AsyncMock(),
                )
                await bot.room_discovery_callback(
                    SimpleNamespace(callback_query=skip_query), context
                )
                second_card = message.edit_text.await_args.args[0]
                self.assertIn("2 / 2", second_card)
                self.assertIn("Second room", second_card)
                self.assertNotIn("First room", second_card)

                join_query = SimpleNamespace(
                    data=f"rd:join:{session_id}:{second_room_id}",
                    from_user=SimpleNamespace(id=applicant_id),
                    message=message,
                    answer=AsyncMock(),
                )
                await bot.room_discovery_callback(
                    SimpleNamespace(callback_query=join_query), context
                )
                empty_state = message.edit_text.await_args.args[0]
                self.assertIn(
                    "So‘rovingiz yuborildi. Tashkilotchi tasdiqlamaguncha "
                    "xonaga qo‘shilmaysiz.",
                    empty_state,
                )
                self.assertIn("Hozircha boshqa uchrashuv xonalari yo‘q.", empty_state)
                empty_markup = message.edit_text.await_args.kwargs["reply_markup"]
                empty_callbacks = {
                    button.callback_data
                    for row in empty_markup.inline_keyboard
                    for button in row
                }
                self.assertEqual(empty_callbacks, {"rd:restart", "nav:main"})
                self.assertEqual(
                    bot.database.get_room(second_room_id)["member_count"], 1
                )
                self.assertEqual(
                    bot.database.get_pending_join_request_id(
                        second_room_id, applicant_id
                    )
                    is not None,
                    True,
                )
                context.bot.send_photo.assert_awaited_once()

                restart_query = SimpleNamespace(
                    data="rd:restart",
                    from_user=SimpleNamespace(id=applicant_id),
                    message=message,
                    answer=AsyncMock(),
                )
                await bot.room_discovery_callback(
                    SimpleNamespace(callback_query=restart_query), context
                )
                restarted_card = message.edit_text.await_args.args[0]
                self.assertIn("1 / 1", restarted_card)
                self.assertIn("First room", restarted_card)
                self.assertNotIn("Second room", restarted_card)
            finally:
                bot.database = original_database

    async def test_applicant_caption_respects_telegram_utf16_limit(self) -> None:
        caption = bot.truncate_telegram_text("😀" * 600, 900)
        self.assertEqual(len(caption.encode("utf-16-le")) // 2, 900)

    async def test_join_request_notifies_owner_and_only_approval_adds_member(self) -> None:
        owner_id, applicant_id = 990011, 990022
        cafe_id = bot.database.add_cafe(
            "Workflow Cafe", "Test Street", 41.0, 69.0, "Tea"
        )
        bot.database.save_user_profile(
            user_id=owner_id,
            full_name="Organizer Name",
            photo_file_id="organizer-photo",
            age=30,
            gender="prefer_not_to_say",
            about="Organizes meetups",
            interests="Kofe va kafelar",
            username="organizer",
        )
        room_id = bot.database.create_room(
            cafe_id,
            owner_id,
            datetime.now() + timedelta(days=1),
            2,
            title="Profile-gated meetup",
        )
        bot.database.save_user_profile(
            user_id=applicant_id,
            full_name="Applicant Name",
            photo_file_id="applicant-photo",
            age=27,
            gender="female",
            about="Likes books",
            interests="Kitoblar",
            username="applicant",
        )
        context = SimpleNamespace(
            bot=SimpleNamespace(
                send_message=AsyncMock(),
                send_photo=AsyncMock(),
                create_chat_invite_link=AsyncMock(
                    return_value=SimpleNamespace(invite_link="https://t.me/+one-use")
                ),
            )
        )
        join_query = SimpleNamespace(
            data=f"room_join:{room_id}",
            from_user=SimpleNamespace(id=applicant_id),
            message=SimpleNamespace(reply_text=AsyncMock()),
            answer=AsyncMock(),
        )

        await bot.join_room_callback(
            SimpleNamespace(callback_query=join_query), context
        )

        consent_message = context.bot.send_message.await_args.kwargs
        self.assertIn("yosh", consent_message["text"])
        self.assertIn("bio", consent_message["text"])
        self.assertNotIn("jins", consent_message["text"])
        self.assertEqual(bot.database.get_room(room_id)["member_count"], 1)
        self.assertIsNone(bot.database.get_pending_join_request_id(room_id, applicant_id))

        request_query = SimpleNamespace(
            data=f"join_confirm:{room_id}",
            from_user=SimpleNamespace(id=applicant_id),
            message=SimpleNamespace(edit_message_text=AsyncMock()),
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
        )
        await bot.join_request_confirm_callback(
            SimpleNamespace(callback_query=request_query), context
        )
        request_id = bot.database.get_pending_join_request_id(room_id, applicant_id)
        self.assertIsNotNone(request_id)
        self.assertEqual(bot.database.get_room(room_id)["member_count"], 1)
        context.bot.send_photo.assert_awaited_once()
        applicant_card = context.bot.send_photo.await_args.kwargs
        self.assertEqual(applicant_card["chat_id"], owner_id)
        self.assertIn("Applicant Name", applicant_card["caption"])
        self.assertNotIn("Jins:", applicant_card["caption"])

        bot.database.set_room_chat(room_id, owner_id, -100555666)
        decision_query = SimpleNamespace(
            data=f"join_decision:approve:{request_id}",
            from_user=SimpleNamespace(id=owner_id),
            message=SimpleNamespace(
                caption=applicant_card["caption"],
                edit_message_caption=AsyncMock(),
                reply_text=AsyncMock(),
            ),
            answer=AsyncMock(),
            edit_message_caption=AsyncMock(),
        )
        await bot.join_decision_callback(
            SimpleNamespace(callback_query=decision_query), context
        )
        self.assertEqual(bot.database.get_room(room_id)["member_count"], 2)
        context.bot.create_chat_invite_link.assert_awaited_once()
        invite_args = context.bot.create_chat_invite_link.await_args.kwargs
        self.assertEqual(invite_args["member_limit"], 1)
        self.assertEqual(invite_args["chat_id"], -100555666)
        self.assertIn(
            "https://t.me/+one-use",
            context.bot.send_message.await_args.kwargs["text"],
        )

    async def test_application_registers_room_and_profile_handlers(self) -> None:
        application = bot.build_application("123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        handlers = [
            handler
            for group_handlers in application.handlers.values()
            for handler in group_handlers
        ]
        self.assertTrue(
            any(
                isinstance(handler, bot.ConversationHandler)
                for handler in handlers
            )
        )
        command_names = set().union(
            *(
                handler.commands
                for handler in handlers
                if isinstance(handler, bot.CommandHandler)
            )
        )
        profile_conversation = next(
            handler
            for handler in handlers
            if isinstance(handler, bot.ConversationHandler)
            and any(
                isinstance(entry, bot.CommandHandler)
                and "myprofile" in entry.commands
                for entry in handler.entry_points
            )
        )
        self.assertTrue(
            any(
                isinstance(entry, bot.CallbackQueryHandler)
                and entry.callback == bot.profile_share_callback
                for entry in profile_conversation.entry_points
            )
        )
        for callback in (
            bot.room_members_callback,
            bot.room_member_remove_callback,
            bot.room_member_leave_callback,
        ):
            self.assertTrue(
                any(
                    isinstance(handler, bot.CallbackQueryHandler)
                    and handler.callback == callback
                    for handler in handlers
                )
            )
        profile_commands = set().union(
            *(
                entry.commands
                for entry in profile_conversation.entry_points
                if isinstance(entry, bot.CommandHandler)
            )
        )
        self.assertTrue({"connectroom", "rooms"} <= command_names)
        self.assertIn("myprofile", profile_commands)


if __name__ == "__main__":
    unittest.main()
