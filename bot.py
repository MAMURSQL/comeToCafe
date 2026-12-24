from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)
from telegram.error import TelegramError

from database import CafeDatabase

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

SELECT_CAFE, ROOM_TITLE, ROOM_TIME, ROOM_CAPACITY, ROOM_NOTE = range(5)
RESERVE_CAFE, RESERVE_TIME, RESERVE_PARTY_SIZE, RESERVE_NOTE = range(5, 9)
(
    PROFILE_PHOTO,
    PROFILE_NAME,
    PROFILE_AGE,
    PROFILE_GENDER,
    PROFILE_ABOUT,
    PROFILE_INTERESTS,
    PROFILE_CONFIRM,
    PROFILE_EDIT_TEXT,
    PROFILE_EDIT_AGE,
    PROFILE_EDIT_PHOTO,
    PROFILE_EDIT_GENDER,
    PROFILE_EDIT_INTERESTS,
    ROOM_EDIT_VALUE,
) = range(9, 22)
OCCUPANCY_LEVELS = {"quiet", "moderate", "busy", "full"}
MAX_TEXT_LENGTH = 500
INTEREST_OPTIONS = {
    "coffee": "Kofe va kafelar",
    "boardgames": "Stol o'yinlari",
    "books": "Kitoblar",
    "walking": "Sayr",
    "languages": "Tillar",
    "music": "Musiqa",
    "food": "Taomlar",
    "business": "Tadbirkorlik",
}
GENDER_LABELS = {
    "male": "Erkak",
    "female": "Ayol",
    "other": "Boshqa",
    "prefer_not_to_say": "Ko'rsatishni istamayman",
}

database = CafeDatabase(
    os.environ.get("CAFE_BOT_DB", str(Path(__file__).with_name("cafes.sqlite3")))
)
OWNER_IDS = {
    int(value.strip())
    for value in os.environ.get("CAFE_BOT_OWNER_IDS", "").split(",")
    if value.strip().isdigit()
}
for owner_id in OWNER_IDS:
    database.add_manager(owner_id)


def truncate_telegram_text(text: str, max_utf16_units: int) -> str:
    result = []
    units = 0
    for character in text:
        character_units = 2 if ord(character) > 0xFFFF else 1
        if units + character_units > max_utf16_units:
            break
        result.append(character)
        units += character_units
    return "".join(result)


def cafe_summary(cafe: dict, distance: float | None = None) -> str:
    rating = cafe["average_rating"]
    rating_text = f"{rating:.1f}/5 ({cafe['rating_count']} ratings)" if rating else "No ratings yet"
    occupancy = cafe["occupancy"] or "not reported"
    updated = cafe["occupancy_updated_at"]
    if updated:
        occupancy += f", updated {updated}"
    result = (
        f"#{cafe['id']} · {cafe['name']}\n"
        f"{cafe['address']}\nRating: {rating_text}\nOccupancy: {occupancy}"
    )
    if distance is not None:
        result += f"\nDistance: {distance:.1f} km"
    return result


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("search_cafes", None)
    await update.effective_message.reply_text(
        "Xush kelibsiz! Kerakli bo'limni tanlang.\n"
        "Barcha imkoniyatlar uchun /help buyrug'idan foydalaning.",
        reply_markup=main_menu_keyboard(),
    )


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [
            ["Kafelar", "Uchrashuv xonalari"],
            ["Mening bronlarim", "Yordam"],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data.pop("search_cafes", None)
    await update.effective_message.reply_text(
        "Asosiy menyu:",
        reply_markup=main_menu_keyboard(),
    )


async def text_menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = update.effective_message.text.strip()
    handlers = {
        "Uchrashuv xonalari": rooms_command,
        "Mening bronlarim": my_reservations_command,
        "Yordam": help_command,
    }
    if text == "Kafelar":
        context.user_data.pop("search_cafes", None)
        await cafe_categories(update, context)
        return
    handler = handlers.get(text)
    if handler is not None:
        context.user_data.pop("search_cafes", None)
        await handler(update, context)
        return
    if context.user_data.pop("search_cafes", False):
        cafes = database.list_cafes(text)
        context.user_data["cafe_list"] = cafes
        await send_cafe_choices(update, context, cafes)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (
        "/menu — asosiy menyuni ko'rsatish\n"
        "/cafes [qidiruv] — kafelarni ko'rish\n"
        "/cafe ID — kafe ma'lumoti, menyusi va izohlari\n"
        "/nearby — yaqin kafelarni topish\n"
        "/best — eng yuqori baholangan kafelar\n"
        "/rate ID 1-5 [izoh] — kafega baho berish\n"
        "/comment ID izoh — kafe haqida izoh qoldirish\n"
        "/rooms — uchrashuv xonalari\n"
        "/myprofile — profil yaratish yoki boshqarish\n"
        "/newroom — yangi xona ochish\n"
        "/connectroom XONA_ID — guruh ichida Telegram guruhini ulash\n"
        "/reserve — stol broniga so'rov yuborish\n"
        "/myreservations — bron so'rovlari holati\n"
        "/cancel — joriy amalni bekor qilish\n\n"
        "Kafe menejeri: /addcafe, /setoccupancy ID quiet|moderate|busy|full, "
        "/pendingreservations\n"
        "Bot egasi: /grantmanager TELEGRAM_USER_ID"
    )
    await update.effective_message.reply_text(text)


async def remove_legacy_menu_markup(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except TelegramError:
        logger.exception("Could not remove an obsolete inline menu keyboard")


async def navigation_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    destination = query.data.partition(":")[2]
    if destination == "cafes":
        await query.edit_message_text(
            "Kafe filtrlari:",
            reply_markup=cafe_filter_keyboard(),
        )
    else:
        await query.edit_message_text(
            "Asosiy menyu. Pastdagi doimiy menyudan bo'limni tanlang.",
            reply_markup=None,
        )


async def cafe_categories(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Kafe ro'yxatini tanlang yoki nomi/manzili bo'yicha qidiring:",
        reply_markup=cafe_filter_keyboard(),
    )


def cafe_filter_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Barchasi", callback_data="cafes:all"),
                InlineKeyboardButton("Eng yaxshi kafelar", callback_data="cafes:best"),
            ],
            [
                InlineKeyboardButton("Yonimdagi kafelar", callback_data="cafes:nearby"),
                InlineKeyboardButton("Qidirish", callback_data="cafes:search"),
            ],
            [InlineKeyboardButton("⬅️ Asosiy menyu", callback_data="nav:main")],
        ]
    )


async def send_cafe_choices(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    cafes: list[dict],
    page: int = 0,
) -> None:
    if not cafes:
        await update.effective_message.reply_text(
            "Tanlangan filter bo'yicha kafe topilmadi.",
            reply_markup=cafe_filter_keyboard(),
        )
        return
    page_size = 25
    page = min(max(page, 0), max(0, (len(cafes) - 1) // page_size))
    start_index = page * page_size
    visible_cafes = cafes[start_index : start_index + page_size]
    buttons = [
        [InlineKeyboardButton(cafe["name"], callback_data=f"cafe_detail:{cafe['id']}")]
        for cafe in visible_cafes
    ]
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton("⬅️", callback_data=f"cafes:page:{page - 1}"))
    if start_index + page_size < len(cafes):
        navigation.append(InlineKeyboardButton("➡️", callback_data=f"cafes:page:{page + 1}"))
    if navigation:
        buttons.append(navigation)
    buttons.append(
        [
            InlineKeyboardButton("Barchasi", callback_data="cafes:all"),
            InlineKeyboardButton("Eng yaxshi kafelar", callback_data="cafes:best"),
            InlineKeyboardButton("Yonimdagi kafelar", callback_data="cafes:nearby"),
        ]
    )
    buttons.append([InlineKeyboardButton("⬅️ Filtrlarga qaytish", callback_data="nav:cafes")])
    await update.effective_message.reply_text(
        f"Kafeni tanlang ({start_index + 1}–{start_index + len(visible_cafes)} / {len(cafes)}):",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


async def send_cafe_detail(update: Update, context: ContextTypes.DEFAULT_TYPE, cafe_id: int) -> None:
    cafe = database.get_cafe(cafe_id)
    if cafe is None:
        await update.effective_message.reply_text("Kafe topilmadi.")
        return
    rating_text = (
        f"{cafe['average_rating']:.1f}/5 ({cafe['rating_count']} baho)"
        if cafe["average_rating"]
        else "Baholar yo'q"
    )
    occupancy = cafe["occupancy"] or "ma'lum emas"
    text = (
        f"{cafe['name']}\n"
        f"Manzil: {cafe['address']}\n"
        f"Reyting: {rating_text}\n"
        f"Bosh joy: {occupancy}\n"
        f"Menu: {cafe['menu'] or 'ma’lumot mavjud emas'}\n"
        f"Lokatsiya: {cafe['latitude']:.5f}, {cafe['longitude']:.5f}"
    )
    if cafe.get("occupancy_updated_at"):
        text += f"\nBandlik yangilangan: {cafe['occupancy_updated_at']}"
    text += "\nIsh vaqti: ma'lumot kiritilmagan"
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Bron qilish", callback_data=f"reserve_cafe:{cafe['id']}"),
                InlineKeyboardButton("Yangi xona", callback_data=f"room_cafe:{cafe['id']}"),
            ],
            [
                InlineKeyboardButton("Xonalarni ko'rish", callback_data=f"cafe_rooms:{cafe['id']}"),
                InlineKeyboardButton("Menu va reyting", callback_data=f"cafe_review:{cafe['id']}"),
            ],
            [InlineKeyboardButton("⬅️ Kafelar ro'yxati", callback_data="nav:cafes")],
        ]
    )
    photo_url = cafe.get("photo_url")
    await update.effective_message.reply_text(text[:4000], reply_markup=keyboard)
    if photo_url:
        await update.effective_message.reply_photo(photo=photo_url, caption=cafe["name"])


async def cafes_category_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    choice = query.data.partition(":")[2]
    if choice.startswith("page:"):
        page = int(choice.partition(":")[2])
        cafes = context.user_data.get("cafe_list", database.list_cafes())
        await send_cafe_choices(update, context, cafes, page)
        return
    if choice == "nearby":
        await nearby_command(update, context)
        return
    if choice == "search":
        context.user_data["search_cafes"] = True
        await query.message.reply_text("Qidirish uchun kafe nomi yoki manzilini yuboring:")
        return
    context.user_data.pop("search_cafes", None)
    cafes = database.list_cafes()
    if choice == "best":
        cafes = [cafe for cafe in cafes if cafe["average_rating"] is not None]
        cafes.sort(
            key=lambda cafe: (-cafe["average_rating"], -cafe["rating_count"], cafe["name"].lower())
        )
    context.user_data["cafe_list"] = cafes
    await send_cafe_choices(update, context, cafes)


async def cafe_detail_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    cafe_id = int(query.data.partition(":")[2])
    await send_cafe_detail(update, context, cafe_id)


async def cafe_location_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    cafe_id = int(query.data.partition(":")[2])
    cafe = database.get_cafe(cafe_id)
    if cafe is None:
        await query.message.reply_text("Kafe topilmadi.")
        return
    await query.message.reply_location(
        latitude=cafe["latitude"],
        longitude=cafe["longitude"],
    )


async def cafe_review_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    cafe_id = int(query.data.partition(":")[2])
    cafe = database.get_cafe(cafe_id)
    if cafe is None:
        await query.message.reply_text("Kafe topilmadi.")
        return
    reviews = database.get_reviews(cafe_id)
    rating_text = (
        f"{cafe['average_rating']:.1f}/5 ({cafe['rating_count']} baho)"
        if cafe["average_rating"] is not None
        else "Baholar yo'q"
    )
    text = f"Menu: {cafe['menu'] or 'ma’lumot mavjud emas'}\nReyting: {rating_text}"
    if reviews:
        text += "\n\nSo'nggi izoh va baholar:"
        for review in reviews:
            label = f"{review['rating']}/5" if review["rating"] is not None else "Izoh"
            if review["comment"]:
                text += f"\n• {label}: {review['comment']}"
            else:
                text += f"\n• {label}"
    await query.message.reply_text(
        text[:4000]
        + f"\n\nBaholash: /rate {cafe_id} 1-5 [izoh]"
        + f"\nIzoh qoldirish: /comment {cafe_id} izohingiz"
    )


async def cafe_rooms_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    cafe_id = int(query.data.partition(":")[2])
    cafe = database.get_cafe(cafe_id)
    if cafe is None:
        await query.message.reply_text("Kafe topilmadi.")
        return
    await send_rooms(update, database.list_rooms(cafe_id), cafe["name"])


async def cafes_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args).strip()
    cafes = database.list_cafes(query)
    if not cafes:
        message = "No cafes found." if query else "No cafes are listed yet. Ask the bot owner to add some."
        await update.effective_message.reply_text(message)
        return
    context.user_data["cafe_list"] = cafes
    await send_cafe_choices(update, context, cafes)


async def cafe_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /cafe ID")
        return
    cafe = database.get_cafe(int(context.args[0]))
    if cafe is None:
        await update.effective_message.reply_text("Cafe not found.")
        return
    reviews = database.get_reviews(cafe["id"])
    menu = cafe["menu"] or "Menu not available."
    text = f"{cafe_summary(cafe)}\n\nMenu:\n{menu}"
    if reviews:
        text += "\n\nRecent ratings/comments:"
        for review in reviews:
            label = f"{review['rating']}/5" if review["rating"] is not None else "Comment"
            if review["comment"]:
                text += f"\n• {label}: {review['comment']}"
            else:
                text += f"\n• {label}"
    await update.effective_message.reply_text(text[:4000])


async def best_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cafes = [cafe for cafe in database.list_cafes() if cafe["average_rating"] is not None]
    cafes.sort(key=lambda cafe: (-cafe["average_rating"], -cafe["rating_count"], cafe["name"].lower()))
    if not cafes:
        await update.effective_message.reply_text("There are no ratings yet.")
        return
    context.user_data["cafe_list"] = cafes[:10]
    await send_cafe_choices(update, context, context.user_data["cafe_list"])


async def nearby_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    keyboard = ReplyKeyboardMarkup(
        [[KeyboardButton("Lokatsiyani yuborish", request_location=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await update.effective_message.reply_text(
        "Yaqin kafelarni topish uchun lokatsiyangizni yuboring.",
        reply_markup=keyboard,
    )


async def location_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    location = update.effective_message.location
    cafes = database.nearby_cafes(location.latitude, location.longitude)
    if not cafes:
        await update.effective_message.reply_text(
            "Hozircha kafe ro'yxati bo'sh.", reply_markup=main_menu_keyboard()
        )
        return
    context.user_data["cafe_list"] = cafes
    await send_cafe_choices(update, context, cafes)
    await update.effective_message.reply_text(
        "Asosiy menyuga qaytish uchun tugmalardan foydalaning.",
        reply_markup=main_menu_keyboard(),
    )


async def rate_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if len(context.args) < 2 or not context.args[0].isdigit() or not context.args[1].isdigit():
        await update.effective_message.reply_text("Usage: /rate ID 1-5 [optional comment]")
        return
    cafe_id, rating = int(context.args[0]), int(context.args[1])
    if not 1 <= rating <= 5:
        await update.effective_message.reply_text("Rating must be from 1 to 5.")
        return
    comment = " ".join(context.args[2:]).strip() or None
    if comment and len(comment) > MAX_TEXT_LENGTH:
        await update.effective_message.reply_text("Please keep comments to 500 characters or fewer.")
        return
    if not database.save_rating(cafe_id, update.effective_user.id, rating, comment):
        await update.effective_message.reply_text("Cafe not found.")
        return
    await update.effective_message.reply_text("Thanks! Your rating has been saved.")


async def comment_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if len(context.args) < 2 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /comment ID your comment")
        return
    comment = " ".join(context.args[1:]).strip()
    if not comment or len(comment) > MAX_TEXT_LENGTH:
        await update.effective_message.reply_text("Comments must be 1–500 characters.")
        return
    if not database.save_comment(int(context.args[0]), update.effective_user.id, comment):
        await update.effective_message.reply_text("Cafe not found.")
        return
    await update.effective_message.reply_text("Your comment has been saved.")


async def add_cafe_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not database.is_manager(update.effective_user.id):
        await update.effective_message.reply_text("This command is for cafe managers.")
        return
    raw = update.effective_message.text.partition(" ")[2].strip()
    fields = [field.strip() for field in raw.split("|")]
    if len(fields) not in {5, 6} or not fields[0] or not fields[1] or not fields[4]:
        await update.effective_message.reply_text(
            "Usage: /addcafe Name | Address | latitude | longitude | menu items "
            "| photo_url"
        )
        return
    try:
        latitude, longitude = float(fields[2]), float(fields[3])
    except ValueError:
        await update.effective_message.reply_text("Latitude and longitude must be numbers.")
        return
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        await update.effective_message.reply_text("Coordinates are out of range.")
        return
    photo_url = fields[5][:500] if len(fields) == 6 else ""
    cafe_id = database.add_cafe(
        fields[0][:120], fields[1][:250], latitude, longitude, fields[4][:1000], photo_url
    )
    await update.effective_message.reply_text(f"Cafe added with ID {cafe_id}.")


async def set_occupancy_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not database.is_manager(update.effective_user.id):
        await update.effective_message.reply_text("This command is for cafe managers.")
        return
    if (
        len(context.args) != 2
        or not context.args[0].isdigit()
        or context.args[1].lower() not in OCCUPANCY_LEVELS
    ):
        await update.effective_message.reply_text(
            "Usage: /setoccupancy ID quiet|moderate|busy|full"
        )
        return
    if not database.set_occupancy(int(context.args[0]), context.args[1].lower()):
        await update.effective_message.reply_text("Cafe not found.")
        return
    await update.effective_message.reply_text("Occupancy updated.")


async def grant_manager_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id not in OWNER_IDS:
        await update.effective_message.reply_text("Only the configured bot owner can grant managers.")
        return
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /grantmanager TELEGRAM_USER_ID")
        return
    database.add_manager(int(context.args[0]))
    await update.effective_message.reply_text("Manager access granted.")


def profile_card_text(profile: dict) -> str:
    gender = GENDER_LABELS.get(profile["gender"], profile["gender"])
    lines = [
        f"Mening profilim\n"
        f"Ism: {profile['full_name']}\n"
        f"Rasm: yuklangan\n"
        f"Yosh: {profile['age']}\n"
        f"Jins: {gender}\n"
        f"Men haqimda: {profile['about'] or 'Kiritilmagan'}\n"
        f"Qiziqishlar: {profile['interests'] or 'Kiritilmagan'}",
        f"Telegram: @{profile['username']}" if profile["username"] else "Telegram: ko'rsatilmagan",
        f"Profil: {'ommaviy' if profile['is_public'] else 'maxfiy'}",
        f"Yoshni ko'rsatish: {'ha' if profile['show_age'] else 'yo‘q'}",
        f"Jinsni ko'rsatish: "
        f"{'ha' if profile['show_gender'] and profile['gender'] != 'prefer_not_to_say' else 'yo‘q'}",
        f"Bio'ni ko'rsatish: {'ha' if profile['show_about'] else 'yo‘q'}",
        f"Qiziqishlarni ko'rsatish: {'ha' if profile['show_interests'] else 'yo‘q'}",
        f"Username'ni ko'rsatish: {'ha' if profile['show_username'] else 'yo‘q'}",
        "Telegram ma'lumotlarimni xona qatnashchilariga ko'rsatish: "
        f"{'ha' if profile['share_room_contacts'] else 'yo‘q'}",
    ]
    return "\n".join(lines)


def profile_keyboard(profile: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Ismni o'zgartirish", callback_data="profile:edit:full_name"),
                InlineKeyboardButton("Rasmni o'zgartirish", callback_data="profile:edit:photo"),
            ],
            [
                InlineKeyboardButton("Yoshni o'zgartirish", callback_data="profile:edit:age"),
                InlineKeyboardButton("Jinsni o'zgartirish", callback_data="profile:edit:gender"),
            ],
            [
                InlineKeyboardButton("Bio'ni o'zgartirish", callback_data="profile:edit:about"),
                InlineKeyboardButton(
                    "Qiziqishlarni o'zgartirish",
                    callback_data="profile:edit:interests",
                ),
            ],
            [
                InlineKeyboardButton(
                    "Profilni ommaviy qilish" if not profile["is_public"] else "Profilni maxfiy qilish",
                    callback_data="profile:toggle:is_public",
                )
            ],
            [
                InlineKeyboardButton(
                    f"Yosh: {'ko‘rinadi' if profile['show_age'] else 'yashirin'}",
                    callback_data="profile:toggle:show_age",
                ),
                InlineKeyboardButton(
                    f"Jins: {'ko‘rinadi' if profile['show_gender'] else 'yashirin'}",
                    callback_data="profile:toggle:show_gender",
                ),
            ],
            [
                InlineKeyboardButton(
                    f"Bio: {'ko‘rinadi' if profile['show_about'] else 'yashirin'}",
                    callback_data="profile:toggle:show_about",
                ),
                InlineKeyboardButton(
                    f"Qiziqishlar: {'ko‘rinadi' if profile['show_interests'] else 'yashirin'}",
                    callback_data="profile:toggle:show_interests",
                ),
            ],
            [
                InlineKeyboardButton(
                    f"Username: {'ko‘rinadi' if profile['show_username'] else 'yashirin'}",
                    callback_data="profile:toggle:show_username",
                )
            ],
            [
                InlineKeyboardButton(
                    "Xona qatnashchilariga Telegram: "
                    f"{'yoqilgan' if profile['share_room_contacts'] else 'o‘chiq'}",
                    callback_data="profile:toggle:share_room_contacts",
                )
            ],
        ]
    )


async def send_profile_card(message: Message, profile: dict) -> None:
    await message.reply_photo(
        photo=profile["photo_file_id"],
        caption=profile["full_name"],
    )
    await message.reply_text(
        profile_card_text(profile),
        reply_markup=profile_keyboard(profile),
    )


def profile_gender_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Erkak", callback_data="profile_gender:male"),
                InlineKeyboardButton("Ayol", callback_data="profile_gender:female"),
            ],
            [
                InlineKeyboardButton("Boshqa", callback_data="profile_gender:other"),
                InlineKeyboardButton(
                    "Ko'rsatishni istamayman",
                    callback_data="profile_gender:prefer_not_to_say",
                ),
            ],
        ]
    )


def profile_interests_keyboard(selected: list[str]) -> InlineKeyboardMarkup:
    buttons = []
    for key, label in INTEREST_OPTIONS.items():
        mark = "✅ " if key in selected else ""
        buttons.append(
            [InlineKeyboardButton(f"{mark}{label}", callback_data=f"profile_interest:{key}")]
        )
    buttons.append(
        [InlineKeyboardButton("Tayyor", callback_data="profile_interest:done")]
    )
    return InlineKeyboardMarkup(buttons)


async def profile_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()
        message = update.callback_query.message
    else:
        message = update.effective_message
    if update.effective_chat.type != "private":
        await message.reply_text(
            "Profil maxfiyligi uchun /myprofile buyrug'ini bot bilan shaxsiy chatda yuboring."
        )
        return ConversationHandler.END
    profile = database.get_user_profile(update.effective_user.id)
    if profile is not None:
        await send_profile_card(message, profile)
        return ConversationHandler.END
    context.user_data["profile_registration"] = True
    context.user_data["profile_form"] = {}
    await message.reply_text(
        "Profil yaratishni boshlaymiz. Iltimos, profil rasmingizni yuboring."
    )
    return PROFILE_PHOTO


async def my_profile_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    if update.effective_chat.type != "private":
        await update.effective_message.reply_text(
            "Profil maxfiyligi uchun /myprofile buyrug'ini bot bilan shaxsiy chatda yuboring."
        )
        return ConversationHandler.END
    profile = database.get_user_profile(update.effective_user.id)
    if profile is None:
        return await profile_start(update, context)
    await send_profile_card(update.effective_message, profile)
    return ConversationHandler.END


async def profile_action_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    await query.answer()
    _, action, value = query.data.split(":", 2)
    user_id = query.from_user.id
    if query.message.chat.type != "private" or query.message.chat.id != user_id:
        await query.message.reply_text(
            "Profil sozlamalarini faqat bot bilan shaxsiy chatda o'zgartirish mumkin."
        )
        return ConversationHandler.END
    profile = database.get_user_profile(user_id)
    if profile is None:
        await query.message.reply_text(
            "Avval profilingizni to'ldiring.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("Profilni to'ldirish", callback_data="profile:start")]]
            ),
        )
        return ConversationHandler.END
    if action == "toggle":
        if value not in {
            "is_public",
            "show_age",
            "show_gender",
            "show_about",
            "show_interests",
            "show_username",
            "share_room_contacts",
        }:
            await query.message.reply_text("Profil sozlamasi topilmadi.")
            return ConversationHandler.END
        field = value
        if field == "share_room_contacts" and not profile[field]:
            await query.edit_message_text(
                "Bu sozlamani yoqsangiz, faqat tasdiqlangan xona qatnashchilari "
                "va tashkilotchi to‘liq ismingiz, profil rasmingiz hamda "
                "username va Telegram profilingiz havolasini (username bo‘lsa "
                "va uni ko‘rsatishga ruxsat bergan bo‘lsangiz) ko‘ra oladi. "
                "Telefon raqamingiz bot orqali hech qachon ulashilmaydi. "
                "Davom etasizmi?",
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "Yoqish", callback_data="profile_share:enable"
                            ),
                            InlineKeyboardButton(
                                "Bekor qilish", callback_data="profile_share:cancel"
                            ),
                        ]
                    ]
                ),
            )
            return ConversationHandler.END
        if field == "show_gender" and profile["gender"] == "prefer_not_to_say":
            await query.edit_message_text(
                "Jinsni ko'rsatmaslik tanlangan. Jinsni ko'rsatish uchun avval "
                "profilingizdagi jins tanlovini o'zgartiring.",
                reply_markup=profile_keyboard(profile),
            )
            return ConversationHandler.END
        database.update_profile_visibility(user_id, field, not bool(profile[field]))
        profile = database.get_user_profile(user_id)
        await query.edit_message_text(
            profile_card_text(profile),
            reply_markup=profile_keyboard(profile),
        )
        return ConversationHandler.END
    if action != "edit":
        return ConversationHandler.END
    context.user_data["profile_registration"] = False
    context.user_data["profile_edit_field"] = value
    prompts = {
        "full_name": ("Yangi to'liq ismingizni yuboring:", PROFILE_EDIT_TEXT),
        "photo": ("Yangi profil rasmini yuboring:", PROFILE_EDIT_PHOTO),
        "age": ("Yoshingizni 1 dan 120 gacha butun son bilan yuboring:", PROFILE_EDIT_AGE),
        "gender": ("Jinsingizni tanlang:", PROFILE_EDIT_GENDER),
        "about": ("Yangi bio matnini yuboring (o'chirish uchun -):", PROFILE_EDIT_TEXT),
        "interests": ("Qiziqishlarni tanlang:", PROFILE_EDIT_INTERESTS),
    }
    if value not in prompts:
        await query.message.reply_text("Profil maydoni topilmadi.")
        return ConversationHandler.END
    prompt, state = prompts[value]
    if value == "gender":
        await query.message.reply_text(prompt, reply_markup=profile_gender_keyboard())
    elif value == "interests":
        context.user_data["profile_interests"] = [
            key
            for key, label in INTEREST_OPTIONS.items()
            if label in profile["interests"].split(", ")
        ]
        await query.message.reply_text(
            prompt,
            reply_markup=profile_interests_keyboard(context.user_data["profile_interests"]),
        )
    else:
        await query.message.reply_text(prompt)
    return state


async def profile_share_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    if query.message.chat.type != "private" or query.message.chat.id != user_id:
        await query.message.reply_text(
            "Profil sozlamalarini faqat bot bilan shaxsiy chatda o'zgartirish mumkin."
        )
        return ConversationHandler.END
    profile = database.get_user_profile(user_id)
    if profile is None:
        await query.message.reply_text("Avval profilingizni to'ldiring.")
        return ConversationHandler.END
    if query.data == "profile_share:enable":
        database.update_profile_visibility(user_id, "share_room_contacts", True)
    profile = database.get_user_profile(user_id)
    await query.edit_message_text(
        profile_card_text(profile),
        reply_markup=profile_keyboard(profile),
    )
    return ConversationHandler.END


async def profile_photo_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    context.user_data["profile_form"]["photo_file_id"] = (
        update.effective_message.photo[-1].file_id
    )
    await update.effective_message.reply_text("To'liq ismingizni yuboring:")
    return PROFILE_NAME


async def profile_name_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    value = update.effective_message.text.strip()
    if not value or len(value) > 100:
        await update.effective_message.reply_text("Ism 1–100 belgi bo'lishi kerak.")
        return PROFILE_NAME
    context.user_data["profile_form"]["full_name"] = value
    await update.effective_message.reply_text("Yoshingizni 1 dan 120 gacha butun son bilan yuboring:")
    return PROFILE_AGE


async def profile_age_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    value = update.effective_message.text.strip()
    if not value.isdigit() or not 1 <= int(value) <= 120:
        await update.effective_message.reply_text("Yosh 1 dan 120 gacha butun son bo'lishi kerak.")
        return PROFILE_AGE
    context.user_data["profile_form"]["age"] = int(value)
    await update.effective_message.reply_text(
        "Jinsingizni tanlang:", reply_markup=profile_gender_keyboard()
    )
    return PROFILE_GENDER


async def profile_gender_selected(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    await query.answer()
    gender = query.data.partition(":")[2]
    if gender not in GENDER_LABELS:
        await query.message.reply_text("Jins tanlovi yaroqsiz.")
        return PROFILE_GENDER
    if context.user_data.get("profile_registration"):
        context.user_data["profile_form"]["gender"] = gender
        await query.message.reply_text("O'zingiz haqingizda qisqacha yozing (bo'sh qoldirish uchun -):")
        return PROFILE_ABOUT
    database.update_profile_field(query.from_user.id, "gender", gender)
    profile = database.get_user_profile(query.from_user.id)
    await query.edit_message_text("Jins ma'lumoti yangilandi.")
    await send_profile_card(query.message, profile)
    return ConversationHandler.END


async def profile_about_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    value = update.effective_message.text.strip()
    if len(value) > MAX_TEXT_LENGTH:
        await update.effective_message.reply_text("Bio 500 belgidan oshmasin.")
        return PROFILE_ABOUT
    context.user_data["profile_form"]["about"] = "" if value == "-" else value
    context.user_data["profile_interests"] = []
    await update.effective_message.reply_text(
        "Qiziqishlaringizni tanlang (bir nechta tanlash mumkin):",
        reply_markup=profile_interests_keyboard([]),
    )
    return PROFILE_INTERESTS


async def profile_interest_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    await query.answer()
    choice = query.data.partition(":")[2]
    selected = context.user_data.setdefault("profile_interests", [])
    if choice != "done":
        if choice not in INTEREST_OPTIONS:
            await query.message.reply_text("Qiziqish tanlovi topilmadi.")
            return (
                PROFILE_INTERESTS
                if context.user_data.get("profile_registration")
                else PROFILE_EDIT_INTERESTS
            )
        if choice in selected:
            selected.remove(choice)
        else:
            selected.append(choice)
        await query.edit_message_reply_markup(
            reply_markup=profile_interests_keyboard(selected)
        )
        return (
            PROFILE_INTERESTS
            if context.user_data.get("profile_registration")
            else PROFILE_EDIT_INTERESTS
        )
    if not selected:
        await query.message.reply_text("Kamida bitta qiziqishni tanlang.")
        return (
            PROFILE_INTERESTS
            if context.user_data.get("profile_registration")
            else PROFILE_EDIT_INTERESTS
        )
    interests = ", ".join(INTEREST_OPTIONS[key] for key in selected)
    if context.user_data.get("profile_registration"):
        context.user_data["profile_form"]["interests"] = interests
        form = context.user_data["profile_form"]
        preview = (
            "Profil ko'rinishi:\n"
            f"Ism: {form['full_name']}\n"
            f"Yosh: {form['age']}\n"
            f"Jins: {GENDER_LABELS[form['gender']]}\n"
            f"Men haqimda: {form['about'] or 'Kiritilmagan'}\n"
            f"Qiziqishlar: {interests}\n\n"
            "Tasdiqlasangiz profil saqlanadi. Profil maxfiy bo'ladi. "
            "Jinsingiz tashkilotchiga ko'rsatilmaydi; ko'rinish sozlamalarini "
            "keyin profilingizdan o'zgartirishingiz mumkin."
        )
        await query.message.reply_photo(
            photo=form["photo_file_id"],
            caption=f"Profil rasmi: {form['full_name']}",
        )
        await query.message.reply_text(
            preview,
            reply_markup=InlineKeyboardMarkup(
                [[
                    InlineKeyboardButton("Tasdiqlash", callback_data="profile:confirm"),
                    InlineKeyboardButton("Qaytadan", callback_data="profile:restart"),
                ]]
            ),
        )
        return PROFILE_CONFIRM
    database.update_profile_field(query.from_user.id, "interests", interests)
    context.user_data.pop("profile_interests", None)
    profile = database.get_user_profile(query.from_user.id)
    await send_profile_card(query.message, profile)
    return ConversationHandler.END


async def profile_confirm_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    await query.answer()
    if query.data == "profile:restart":
        context.user_data["profile_form"] = {}
        await query.message.reply_text("Profil rasmingizni yuboring:")
        return PROFILE_PHOTO
    form = context.user_data.pop("profile_form")
    database.save_user_profile(
        user_id=query.from_user.id,
        full_name=form["full_name"],
        photo_file_id=form["photo_file_id"],
        age=form["age"],
        gender=form["gender"],
        about=form["about"],
        interests=form["interests"],
        username=query.from_user.username,
    )
    context.user_data.pop("profile_registration", None)
    await query.edit_message_text("Profilingiz saqlandi.")
    profile = database.get_user_profile(query.from_user.id)
    await send_profile_card(query.message, profile)
    return ConversationHandler.END


async def profile_edit_text_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    field = context.user_data.get("profile_edit_field")
    value = update.effective_message.text.strip()
    if field == "full_name" and (not value or len(value) > 100):
        await update.effective_message.reply_text("Ism 1–100 belgi bo'lishi kerak.")
        return PROFILE_EDIT_TEXT
    if field == "about" and len(value) > MAX_TEXT_LENGTH:
        await update.effective_message.reply_text("Bio 500 belgidan oshmasin.")
        return PROFILE_EDIT_TEXT
    database.update_profile_field(
        update.effective_user.id, field, "" if field == "about" and value == "-" else value
    )
    context.user_data.pop("profile_edit_field", None)
    profile = database.get_user_profile(update.effective_user.id)
    await send_profile_card(update.effective_message, profile)
    return ConversationHandler.END


async def profile_edit_age_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    value = update.effective_message.text.strip()
    if not value.isdigit() or not 1 <= int(value) <= 120:
        await update.effective_message.reply_text("Yosh 1 dan 120 gacha bo'lishi kerak.")
        return PROFILE_EDIT_AGE
    database.update_profile_field(update.effective_user.id, "age", int(value))
    context.user_data.pop("profile_edit_field", None)
    profile = database.get_user_profile(update.effective_user.id)
    await send_profile_card(update.effective_message, profile)
    return ConversationHandler.END


async def profile_edit_photo_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    database.update_profile_field(
        update.effective_user.id,
        "photo_file_id",
        update.effective_message.photo[-1].file_id,
    )
    context.user_data.pop("profile_edit_field", None)
    profile = database.get_user_profile(update.effective_user.id)
    await send_profile_card(update.effective_message, profile)
    return ConversationHandler.END


async def cancel_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("profile_form", None)
    context.user_data.pop("profile_interests", None)
    context.user_data.pop("profile_registration", None)
    context.user_data.pop("profile_edit_field", None)
    await update.effective_message.reply_text("Profil amali bekor qilindi.")
    return ConversationHandler.END


def public_profile_text(profile: dict, heading: str) -> str:
    lines = [heading, f"Ism: {profile['full_name']}"]
    if profile["username"]:
        lines.extend(
            [
                f"Telegram: @{profile['username']}",
                f"Profil havolasi: https://t.me/{profile['username']}",
            ]
        )
    if profile["age"] is not None:
        lines.append(f"Yosh: {profile['age']}")
    if profile["about"]:
        lines.append(f"Men haqimda: {profile['about']}")
    if profile["interests"]:
        lines.append(f"Qiziqishlar: {profile['interests']}")
    return "\n".join(lines)


async def public_profile_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    user_id = int(query.data.partition(":")[2])
    profile = database.get_public_profile(user_id)
    if profile is None:
        await query.message.reply_text(
            "Bu profil maxfiy yoki hali to'liq to'ldirilmagan."
        )
        return
    await query.message.reply_photo(
        photo=profile["photo_file_id"],
        caption=truncate_telegram_text(
            public_profile_text(profile, "Tashkilotchi profili"), 900
        ),
    )


def reservation_text(reservation: dict, username: str | None = None) -> str:
    user_label = f"@{username}" if username else f"Telegram user {reservation['user_id']}"
    text = (
        f"Reservation request #{reservation['id']} · {reservation['cafe_name']}\n"
        f"{reservation['cafe_address']}\n"
        f"Requested time: {reservation['starts_at']} (local cafe time)\n"
        f"Party size: {reservation['party_size']}\n"
        f"Requested by: {user_label} (ID {reservation['user_id']})\n"
        f"Status: {reservation['status']}"
    )
    if reservation["note"]:
        text += f"\nNote: {reservation['note']}"
    return text


async def reserve_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    cafes = database.list_cafes()
    if not cafes:
        await update.effective_message.reply_text("There are no cafes available to reserve yet.")
        return ConversationHandler.END
    buttons = [
        [
            InlineKeyboardButton(
                f"#{cafe['id']} {cafe['name']}", callback_data=f"reserve_cafe:{cafe['id']}"
            )
        ]
        for cafe in cafes[:30]
    ]
    await update.effective_message.reply_text(
        "Choose the cafe to request a table at:", reply_markup=InlineKeyboardMarkup(buttons)
    )
    return RESERVE_CAFE


async def select_reservation_cafe(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    await query.answer()
    cafe_id = int(query.data.partition(":")[2])
    cafe = database.get_cafe(cafe_id)
    if cafe is None:
        await query.message.reply_text("That cafe is no longer available. Start again with /reserve.")
        return ConversationHandler.END
    context.user_data["reservation_cafe_id"] = cafe_id
    await query.message.reply_text(
        f"Cafe: {cafe['name']}\n"
        "What date and time would you like? Use YYYY-MM-DD HH:MM in the cafe’s local time."
    )
    return RESERVE_TIME


async def reservation_time(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    try:
        starts_at = datetime.strptime(update.effective_message.text.strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        await update.effective_message.reply_text(
            "Use YYYY-MM-DD HH:MM, for example 2026-12-30 18:30."
        )
        return RESERVE_TIME
    if starts_at <= datetime.now():
        await update.effective_message.reply_text("Choose a future date and time.")
        return RESERVE_TIME
    context.user_data["reservation_starts_at"] = starts_at
    await update.effective_message.reply_text("How many people will be in your party? (1–30)")
    return RESERVE_PARTY_SIZE


async def reservation_party_size(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    value = update.effective_message.text.strip()
    if not value.isdigit() or not 1 <= int(value) <= 30:
        await update.effective_message.reply_text("Enter a whole number from 1 to 30.")
        return RESERVE_PARTY_SIZE
    context.user_data["reservation_party_size"] = int(value)
    await update.effective_message.reply_text(
        "Add an optional note for the cafe, or send - for none."
    )
    return RESERVE_NOTE


async def reservation_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    note = update.effective_message.text.strip()
    if len(note) > 250:
        await update.effective_message.reply_text("Please keep the note to 250 characters or fewer.")
        return RESERVE_NOTE
    reservation_id = database.create_reservation(
        cafe_id=context.user_data.pop("reservation_cafe_id"),
        user_id=update.effective_user.id,
        starts_at=context.user_data.pop("reservation_starts_at"),
        party_size=context.user_data.pop("reservation_party_size"),
        note="" if note == "-" else note,
    )
    if reservation_id is None:
        await update.effective_message.reply_text("Cafe not found; please start again.")
        return ConversationHandler.END

    reservation = database.get_reservation(reservation_id)
    profile = update.effective_user
    for manager_id in database.manager_ids():
        try:
            await context.bot.send_message(
                chat_id=manager_id,
                text=reservation_text(reservation, profile.username),
                reply_markup=InlineKeyboardMarkup(
                    [[
                        InlineKeyboardButton(
                            "Approve", callback_data=f"reservation:approve:{reservation_id}"
                        ),
                        InlineKeyboardButton(
                            "Decline", callback_data=f"reservation:decline:{reservation_id}"
                        ),
                    ]]
                ),
            )
        except TelegramError:
            logger.exception(
                "Could not notify manager %s about reservation %s",
                manager_id,
                reservation_id,
            )
    await update.effective_message.reply_text(
        f"So'rov yuborildi! #{reservation_id} bron so'rovi cafe boshqaruviga yuborildi.\n"
        "Admin tasdiqlaguncha holat: kutilmoqda. /myreservations orqali kuzating."
    )
    return ConversationHandler.END


async def my_reservations_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    reservations = database.list_user_reservations(update.effective_user.id)
    if not reservations:
        await update.effective_message.reply_text("You have no reservation requests.")
        return
    status_uz = {"pending": "kutilmoqda", "approved": "tasdiqlangan", "declined": "rad etilgan"}
    messages = []
    for reservation in reservations:
        text = reservation_text(reservation)
        text = text.replace(
            f"Status: {reservation['status']}",
            f"Holat: {status_uz.get(reservation['status'], reservation['status'])}",
        )
        messages.append(text)
    await update.effective_message.reply_text("\n\n".join(messages))


async def pending_reservations_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    if not database.is_manager(update.effective_user.id):
        await update.effective_message.reply_text("This command is for cafe managers.")
        return
    reservations = database.list_pending_reservations()
    if not reservations:
        await update.effective_message.reply_text("There are no pending reservation requests.")
        return
    for reservation in reservations[:20]:
        keyboard = InlineKeyboardMarkup(
            [[
                InlineKeyboardButton(
                    "Approve", callback_data=f"reservation:approve:{reservation['id']}"
                ),
                InlineKeyboardButton(
                    "Decline", callback_data=f"reservation:decline:{reservation['id']}"
                ),
            ]]
        )
        await update.effective_message.reply_text(
            reservation_text(reservation), reply_markup=keyboard
        )


async def reservation_decision_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    if not database.is_manager(query.from_user.id):
        await query.message.reply_text("Only cafe managers can decide reservation requests.")
        return
    _, decision, reservation_id_text = query.data.split(":")
    status = "approved" if decision == "approve" else "declined"
    reservation_id = int(reservation_id_text)
    outcome = database.respond_to_reservation(reservation_id, query.from_user.id, status)
    if outcome != "updated":
        message = {
            "already_decided": "This request has already been handled.",
            "missing": "Reservation request not found.",
            "forbidden": "Only cafe managers can decide reservation requests.",
        }.get(outcome, "Could not update this reservation request.")
        await query.message.reply_text(message)
        return
    reservation = database.get_reservation(reservation_id)
    decision_text = "approved" if status == "approved" else "declined"
    decision_uz = "tasdiqlandi" if status == "approved" else "rad etildi"
    await query.edit_message_text(
        reservation_text(reservation).replace(
            f"Status: {reservation['status']}",
            f"Holat: {decision_uz}",
        )
    )
    try:
        await context.bot.send_message(
            chat_id=reservation["user_id"],
            text=(
                f"Sizning #{reservation_id} bron so'rovingiz "
                f"{reservation['cafe_name']} kafesida "
                + ("tasdiqlandi." if status == "approved" else "rad etildi.")
            ),
        )
    except TelegramError:
        logger.exception("Could not notify user about reservation %s", reservation_id)


async def send_rooms(
    update: Update,
    rooms: list[dict],
    cafe_name: str | None = None,
) -> None:
    rooms = [
        room
        for room in rooms
        if room["member_count"] < room["capacity"]
        and room.get("display_status", room["status"]) == "open"
    ]
    if not rooms:
        message = (
            "Bu kafeda ochiq uchrashuv xonalari yo'q."
            if cafe_name
            else "Hozircha ochiq uchrashuv xonalari yo'q."
        )
        back = "nav:cafes" if cafe_name else "rooms:menu"
        label = "⬅️ Kafelarga qaytish" if cafe_name else "⬅️ Orqaga"
        await update.effective_message.reply_text(
            message,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(label, callback_data=back)]]
            ),
        )
        return
    for room in rooms[:15]:
        title = room["title"] or f"Xona #{room['id']}"
        text = (
            f"{title} · {room['cafe_name']}\n"
            f"{room['cafe_address']}\n"
            f"Vaqt: {room['starts_at']} (kafe mahalliy vaqti)\n"
            f"Tasdiqlangan ishtirokchilar (tashkilotchi bilan): "
            f"{room['member_count']}/{room['capacity']}\n"
            f"Kutilayotgan so'rovlar: {room['pending_count']}\n"
            f"Holati: {room.get('display_status', room['status'])}"
        )
        if room["note"]:
            text += f"\nTavsif: {room['note']}"
        buttons = [[
                InlineKeyboardButton("Batafsil", callback_data=f"room_view:{room['id']}"),
                InlineKeyboardButton("Qo'shilish so'rovi", callback_data=f"room_join:{room['id']}"),
            ]]
        if cafe_name:
            buttons.append(
                [InlineKeyboardButton("⬅️ Kafelarga qaytish", callback_data="nav:cafes")]
            )
        else:
            buttons.append(
                [InlineKeyboardButton("⬅️ Orqaga", callback_data="rooms:menu")]
            )
        await update.effective_message.reply_text(
            text, reply_markup=InlineKeyboardMarkup(buttons)
        )


def rooms_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Barcha ochiq xonalar", callback_data="rooms:all")],
            [
                InlineKeyboardButton("Men ochgan xonalar", callback_data="rooms:created"),
                InlineKeyboardButton("Men qo'shilgan xonalar", callback_data="rooms:joined"),
            ],
            [InlineKeyboardButton("Mening profilim", callback_data="profile:start")],
            [InlineKeyboardButton("⬅️ Asosiy menyu", callback_data="nav:main")],
        ]
    )


def discovery_keyboard(session_id: str, room_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton(
                "Qo‘shilish",
                callback_data=f"rd:join:{session_id}:{room_id}",
            ),
            InlineKeyboardButton(
                "Keyingisi",
                callback_data=f"rd:skip:{session_id}:{room_id}",
            ),
        ]]
    )


def discovery_empty_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Qaytadan qidirish", callback_data="rd:restart")],
            [InlineKeyboardButton("Asosiy menyu", callback_data="nav:main")],
        ]
    )


def profile_sharing_notice(profile: dict | None) -> str:
    if profile is None:
        return "Qo‘shilish uchun avval profilingizni to‘ldiring."
    visible_fields = ["to‘liq ism va profil rasmi"]
    if profile["show_age"]:
        visible_fields.append("yosh")
    if profile["show_about"]:
        visible_fields.append("bio")
    if profile["show_interests"]:
        visible_fields.append("qiziqishlar")
    if profile["show_gender"] and profile["gender"] != "prefer_not_to_say":
        visible_fields.append("jins")
    if profile["show_username"] and profile["username"]:
        visible_fields.append("Telegram username")
    return (
        "So‘rov yuborilganda tashkilotchiga ulashiladigan profil ma’lumotlari: "
        + ", ".join(visible_fields)
        + "."
    )


def discovery_room_text(
    room: dict, position: int, total: int, user_id: int, notice: str | None = None
) -> str:
    title = room["title"] or f"Xona #{room['id']}"
    text = (
        f"{position} / {total}\n"
        f"{title} · {room['cafe_name']}\n"
        f"{room['cafe_address']}\n"
        f"Vaqt: {room['starts_at']} (kafe mahalliy vaqti)\n"
        f"Ishtirokchilar: {room['member_count']}/{room['capacity']}\n"
        f"Holati: {room['status']}"
    )
    if room["note"]:
        text += f"\nTavsif: {room['note']}"
    text += f"\n\n{profile_sharing_notice(database.get_user_profile(user_id))}"
    if notice:
        text = f"{notice}\n\n{text}"
    return text


async def edit_discovery_message(
    message: Message, text: str, reply_markup: InlineKeyboardMarkup
) -> None:
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramError:
        logger.exception("Could not edit the room discovery message; sending a replacement")
        await message.reply_text(text, reply_markup=reply_markup)


async def show_next_discovery_room(
    message: Message,
    user_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    session_id: str,
    notice: str | None = None,
) -> None:
    room = None
    while room is None:
        rooms = database.list_discoverable_rooms(user_id, session_id)
        if not rooms:
            context.user_data.pop("room_discovery_room_id", None)
            context.user_data.pop("room_discovery_position", None)
            context.user_data.pop("room_discovery_total", None)
            empty_text = "Hozircha boshqa uchrashuv xonalari yo‘q."
            if notice:
                empty_text = f"{notice}\n\n{empty_text}"
            await edit_discovery_message(
                message, empty_text, discovery_empty_keyboard()
            )
            return
        candidate = rooms[0]
        outcome = database.record_room_discovery_action(
            user_id,
            candidate["id"],
            session_id,
            "VIEWED",
        )
        if outcome == "recorded":
            room = candidate
        elif outcome != "already_seen":
            logger.error(
                "Could not record room %s for discovery session %s: %s",
                candidate["id"],
                session_id,
                outcome,
            )
            raise RuntimeError("Could not persist room discovery history.")

    position = room["processed_count"] + 1
    total = room["processed_count"] + room["remaining_count"]
    context.user_data["room_discovery_room_id"] = room["id"]
    context.user_data["room_discovery_position"] = position
    context.user_data["room_discovery_total"] = total
    await edit_discovery_message(
        message,
        discovery_room_text(room, position, total, user_id, notice),
        discovery_keyboard(session_id, room["id"]),
    )


async def start_room_discovery(
    message: Message,
    user_id: int,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    session_id = uuid4().hex
    context.user_data["room_discovery_session_id"] = session_id
    await show_next_discovery_room(message, user_id, context, session_id)


async def rooms_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Uchrashuv xonalari bo'limi:", reply_markup=rooms_menu_keyboard()
    )


async def rooms_menu_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    choice = query.data.partition(":")[2]
    if choice == "all":
        await start_room_discovery(query.message, query.from_user.id, context)
    elif choice == "created":
        await send_user_rooms(update, database.list_rooms_created_by(query.from_user.id), True)
    elif choice == "joined":
        await send_user_rooms(update, database.list_rooms_joined_by(query.from_user.id), False)
    elif choice == "menu":
        await query.message.reply_text(
            "Uchrashuv xonalari bo'limi:", reply_markup=rooms_menu_keyboard()
        )


async def send_user_rooms(update: Update, rooms: list[dict], is_owner: bool) -> None:
    if not rooms:
        empty = (
            "Siz hali xona ochmagansiz."
            if is_owner
            else "Siz hali boshqa xonaga qo'shilmagansiz."
        )
        await update.effective_message.reply_text(
            empty,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ Orqaga", callback_data="rooms:menu")]]
            ),
        )
        return
    for room in rooms[:20]:
        title = room["title"] or f"Xona #{room['id']}"
        text = (
            f"{title} · {room['cafe_name']}\n"
            f"Vaqt: {room['starts_at']}\n"
            f"Holati: {room['display_status']}\n"
            f"Sig'imi: {room['capacity']}\n"
            f"Tasdiqlangan (tashkilotchi bilan): "
            f"{room['member_count']}/{room['capacity']}\n"
            f"Kutilayotgan so'rovlar: {room['pending_count']}"
        )
        if room["note"]:
            text += f"\nTavsif: {room['note']}"
        actions = [
            InlineKeyboardButton("Batafsil", callback_data=f"room_view:{room['id']}")
        ]
        if is_owner:
            actions.append(
                InlineKeyboardButton("Boshqarish", callback_data=f"room_manage:{room['id']}")
            )
        actions.append(
            InlineKeyboardButton(
                "⬅️ Orqaga",
                callback_data=f"rooms:{'created' if is_owner else 'joined'}",
            )
        )
        await update.effective_message.reply_text(
            text, reply_markup=InlineKeyboardMarkup([actions])
        )


async def room_detail_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    room_id = int(query.data.partition(":")[2])
    room = database.get_room(room_id)
    if room is None:
        await query.message.reply_text("Xona topilmadi.")
        return
    is_organizer = room["creator_id"] == query.from_user.id
    can_view_members = database.can_view_room_members(room_id, query.from_user.id)
    if (
        room["member_count"] >= room["capacity"]
        and not is_organizer
        and not can_view_members
    ):
        try:
            await query.edit_message_text(
                "Bu xona to'lgan va yangi qatnashchilar uchun yopiq."
            )
        except TelegramError:
            logger.exception("Could not replace stale full-room card %s", room_id)
            await query.message.reply_text(
                "Bu xona to'lgan va yangi qatnashchilar uchun yopiq."
            )
        return
    organizer_profile = (
        database.get_user_profile(room["creator_id"])
        if is_organizer and query.message.chat.type == "private"
        else database.get_public_profile(room["creator_id"])
    )
    if organizer_profile is not None:
        await query.message.reply_photo(
            photo=organizer_profile["photo_file_id"],
            caption=truncate_telegram_text(
                public_profile_text(organizer_profile, "Tashkilotchi"), 900
            ),
        )
    elif database.get_user_profile(room["creator_id"]) is None:
        await query.message.reply_text("Tashkilotchi hali profilini to'ldirmagan.")
    else:
        await query.message.reply_text(
            "Tashkilotchi profili maxfiy; uning ma'lumotlari ko'rsatilmaydi."
        )
    title = room["title"] or f"Xona #{room['id']}"
    is_full = room["member_count"] >= room["capacity"]
    can_request_join = room["display_status"] == "open" and not is_full
    display_status = room["display_status"]
    if display_status == "open" and is_full:
        display_status = "to'lgan"
    text = (
        f"{title} · {room['cafe_name']}\n"
        f"Manzil: {room['cafe_address']}\n"
        f"Vaqt: {room['starts_at']} (kafe mahalliy vaqti)\n"
        f"Tasdiqlangan ishtirokchilar (tashkilotchi bilan): "
        f"{room['member_count']}/{room['capacity']}\n"
        f"Kutilayotgan so'rovlar: {room['pending_count']}\n"
        f"Holati: {display_status}"
    )
    if room["note"]:
        text += f"\nTavsif: {room['note']}"
    if room["telegram_chat_id"] is not None:
        text += (
            "\nTelegram guruhi ulangan. Guruh a'zolarining ko'rinishi Telegram'ning "
            "o'z maxfiylik sozlamalariga bog'liq; telefon raqamlari bot orqali "
            "ulashilmaydi."
        )
    if is_organizer:
        management_keyboard = room_management_keyboard(room_id)
        keyboard = InlineKeyboardMarkup(
            [list(row) for row in management_keyboard.inline_keyboard]
            + [[
                InlineKeyboardButton(
                    "Tashkilotchi profilini ko'rish",
                    callback_data="profile:start",
                )
            ]]
        )
    else:
        buttons = []
        if can_request_join:
            buttons.append(
                [
                    InlineKeyboardButton(
                        "Qo'shilish so'rovi", callback_data=f"room_join:{room_id}"
                    )
                ]
            )
        buttons.append(
            [
                InlineKeyboardButton(
                    "Tashkilotchi profilini ko'rish",
                    callback_data=f"room_profile:{room['creator_id']}",
                )
            ]
        )
        if query.message.chat.type == "private" and can_view_members:
            buttons.append(
                [
                    InlineKeyboardButton(
                        "Qatnashchilar", callback_data=f"room_members:{room_id}"
                    )
                ]
            )
        buttons.append([InlineKeyboardButton("⬅️ Orqaga", callback_data="rooms:menu")])
        keyboard = InlineKeyboardMarkup(buttons)
    await query.message.reply_text(
        text, reply_markup=keyboard,
    )


def room_management_keyboard(room_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Xona ma'lumotlari", callback_data=f"room_view:{room_id}")],
            [
                InlineKeyboardButton("Tahrirlash", callback_data=f"room_edit:{room_id}"),
                InlineKeyboardButton("So'rovlar", callback_data=f"room_requests:{room_id}"),
            ],
            [
                InlineKeyboardButton(
                    "Qatnashchilar", callback_data=f"room_members:{room_id}"
                ),
                InlineKeyboardButton("Telegram guruhi", callback_data=f"room_chat:{room_id}"),
            ],
            [
                InlineKeyboardButton("Yopish", callback_data=f"room:close:{room_id}"),
                InlineKeyboardButton("Bekor qilish", callback_data=f"room:cancel:{room_id}"),
            ],
            [InlineKeyboardButton("⬅️ Men ochgan xonalar", callback_data="rooms:created")],
        ]
    )


async def room_management_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    room_id = int(query.data.partition(":")[2])
    room = database.get_room(room_id)
    if room is None:
        await query.message.reply_text("Xona topilmadi.")
        return
    if room["creator_id"] != query.from_user.id:
        await query.message.reply_text("Faqat xona tashkilotchisi uni boshqarishi mumkin.")
        return
    title = room["title"] or f"Xona #{room_id}"
    text = (
        f"Boshqaruv: {title}\n"
        f"Kafe: {room['cafe_name']}\n"
        f"Vaqt: {room['starts_at']}\n"
        f"Holati: {room['display_status']}\n"
        f"Sig'imi: {room['capacity']}\n"
        f"Tasdiqlangan (tashkilotchi bilan): {room['member_count']}\n"
        f"Kutilayotgan so'rovlar: {room['pending_count']}"
    )
    await query.message.reply_text(text, reply_markup=room_management_keyboard(room_id))


async def room_requests_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    room_id = int(query.data.partition(":")[2])
    requests = database.list_room_join_requests(room_id, query.from_user.id)
    if requests is None:
        await query.message.reply_text("Bu xonani boshqarish huquqingiz yo'q.")
        return
    if not requests:
        await query.message.reply_text(
            "Kutilayotgan qo'shilish so'rovlari yo'q.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ Boshqaruvga qaytish", callback_data=f"room_manage:{room_id}")]]
            ),
        )
        return
    for request in requests[:20]:
        await send_join_request_card(context, query.from_user.id, request)
    await query.message.reply_text(
        "⬅️ Xona boshqaruviga qaytish",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Boshqaruv", callback_data=f"room_manage:{room_id}")]]
        ),
    )


def applicant_caption(request: dict) -> str:
    lines = [
        "Xonaga qo'shilish so'rovi",
        f"Ism: {request['full_name']}",
    ]
    if request["show_age"]:
        lines.append(f"Yosh: {request['age']}")
    if request["show_gender"] and request["gender"] != "prefer_not_to_say":
        lines.append(f"Jins: {GENDER_LABELS.get(request['gender'], request['gender'])}")
    if request["show_about"] and request["about"]:
        lines.append(f"Men haqimda: {request['about']}")
    if request["show_interests"] and request["interests"]:
        lines.append(f"Qiziqishlar: {request['interests']}")
    if request["show_username"] and request["username"]:
        lines.append(f"Telegram: @{request['username']}")
    return truncate_telegram_text("\n".join(lines), 900)


async def send_join_request_card(
    context: ContextTypes.DEFAULT_TYPE, organizer_id: int, request: dict
) -> None:
    markup = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton(
                "Tasdiqlash", callback_data=f"join_decision:approve:{request['request_id']}"
            ),
            InlineKeyboardButton(
                "Rad etish", callback_data=f"join_decision:reject:{request['request_id']}"
            ),
        ]]
    )
    await context.bot.send_photo(
        chat_id=organizer_id,
        photo=request["photo_file_id"],
        caption=applicant_caption(request),
        reply_markup=markup,
    )


async def notify_room_organizer(
    context: ContextTypes.DEFAULT_TYPE, room_id: int, requester_id: int
) -> bool:
    room = database.get_room(room_id)
    request_id = database.get_pending_join_request_id(room_id, requester_id)
    if room is None or request_id is None:
        return False
    request = database.get_join_request(request_id, room["creator_id"])
    if request is None:
        return False
    try:
        await send_join_request_card(context, room["creator_id"], request)
        return True
    except TelegramError:
        logger.exception("Could not notify room organizer about request %s", request_id)
        return False


async def room_members_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    if query.message.chat.type != "private":
        await query.message.reply_text(
            "Qatnashchilar ma'lumotlari faqat bot bilan shaxsiy chatda ko'rsatiladi."
        )
        return
    room_id = int(query.data.partition(":")[2])
    members = database.list_room_members(room_id, query.from_user.id)
    if members is None:
        await query.message.reply_text(
            "Qatnashchilar ro'yxati faqat tashkilotchi va tasdiqlangan "
            "qatnashchilar uchun ochiq."
        )
        return
    room = database.get_room(room_id)
    if room is None:
        await query.message.reply_text("Xona topilmadi.")
        return
    if not members:
        await query.message.reply_text("Tasdiqlangan ishtirokchilar yo'q.")
        return
    await query.message.reply_text(
        "Qatnashchilar. Faqat ma'lumot ulashishga rozilik berganlar "
        "ism, profil rasmi va username'ini ko'rsatadi. Telefon raqamlari "
        "bot orqali ulashilmaydi."
        + (
            " Ulangan Telegram guruhida ko'rinish Telegram maxfiylik "
            "sozlamalariga bog'liq."
            if room["telegram_chat_id"] is not None
            else ""
        )
    )
    is_organizer = room["creator_id"] == query.from_user.id
    for member in members:
        if member["full_name"]:
            name = member["full_name"]
        else:
            name = "Ma'lumot ulashilmagan"
        status = (
            "Tashkilotchi"
            if member["membership_status"] == "ORGANIZER"
            else "Tasdiqlangan"
        )
        lines = [f"Ism: {name}", f"Holati: {status}"]
        if member["username"]:
            lines.extend(
                [
                    f"Telegram: @{member['username']}",
                    f"Profil havolasi: https://t.me/{member['username']}",
                ]
            )
        caption = truncate_telegram_text("\n".join(lines), 900)
        markup = None
        if is_organizer and member["membership_status"] != "ORGANIZER":
            markup = InlineKeyboardMarkup(
                [[
                    InlineKeyboardButton(
                        "Xonadan chiqarish",
                        callback_data=(
                            f"room_member_remove:{room_id}:{member['user_id']}"
                        ),
                    )
                ]]
            )
        if member["photo_file_id"]:
            await query.message.reply_photo(
                photo=member["photo_file_id"],
                caption=caption,
                reply_markup=markup,
            )
        else:
            await query.message.reply_text(caption, reply_markup=markup)
    if is_organizer:
        bottom_buttons = [
            InlineKeyboardButton(
                "⬅️ Boshqaruvga qaytish", callback_data=f"room_manage:{room_id}"
            )
        ]
    else:
        bottom_buttons = [
            InlineKeyboardButton(
                "⬅️ Xona tafsiloti", callback_data=f"room_view:{room_id}"
            ),
            InlineKeyboardButton(
                "Xonadan chiqish", callback_data=f"room_member_leave:{room_id}"
            ),
        ]
    await query.message.reply_text(
        "Ishtirokchi ma'lumotlari rozilik o'zgartirilsa keyingi ko'rishda yangilanadi.",
        reply_markup=InlineKeyboardMarkup([bottom_buttons]),
    )


async def room_member_remove_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    _, room_id_text, member_id_text = query.data.split(":")
    room_id = int(room_id_text)
    member_id = int(member_id_text)
    outcome = database.remove_room_member(room_id, query.from_user.id, member_id)
    if outcome != "removed":
        messages = {
            "missing": "Xona topilmadi.",
            "forbidden": "Faqat tashkilotchi qatnashchini chiqarishi mumkin.",
            "organizer": "Tashkilotchini xonadan chiqarib bo'lmaydi.",
            "not_member": "Bu foydalanuvchi tasdiqlangan qatnashchi emas.",
        }
        await query.message.reply_text(
            messages.get(outcome, "Qatnashchini chiqarib bo'lmadi.")
        )
        return
    text = "Qatnashchi xonadan chiqarildi. Uning ro'yxatga kirish huquqi bekor qilindi."
    if query.message.photo:
        await query.edit_message_caption(caption=text, reply_markup=None)
    else:
        await query.edit_message_text(text, reply_markup=None)
    try:
        await context.bot.send_message(
            chat_id=member_id,
            text="Siz xonadan chiqarildingiz. Qatnashchilar ro'yxatiga kirish huquqingiz bekor qilindi.",
        )
    except TelegramError:
        logger.exception(
            "Could not notify removed room member %s for room %s", member_id, room_id
        )


async def room_member_leave_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    room_id = int(query.data.partition(":")[2])
    outcome = database.leave_room(room_id, query.from_user.id)
    messages = {
        "left": "Xonadan chiqdingiz. Endi qatnashchilar ro'yxatiga kira olmaysiz.",
        "missing": "Xona topilmadi.",
        "organizer": "Tashkilotchi o'z xonasidan bu tugma orqali chiqa olmaydi.",
        "not_member": "Siz bu xonaning tasdiqlangan qatnashchisi emassiz.",
    }
    await query.edit_message_text(
        messages.get(outcome, "Xonadan chiqib bo'lmadi."),
        reply_markup=None,
    )


async def room_chat_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    room_id = int(query.data.partition(":")[2])
    room = database.get_room(room_id)
    if room is None:
        await query.message.reply_text("Xona topilmadi.")
    elif room["creator_id"] != query.from_user.id:
        await query.message.reply_text("Bu bo'lim faqat tashkilotchi uchun.")
    elif room["telegram_chat_id"] is None:
        await query.message.reply_text(
            f"Telegram guruhi ulanmagan.\n"
            f"Xona tashkilotchisi guruh yaratib, botni administrator qilsin "
            f"(foydalanuvchilarni taklif qilish ruxsati bilan), so'ng guruhda "
            f"/connectroom {room_id} buyrug'ini yuborsin.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ Boshqaruvga qaytish", callback_data=f"room_manage:{room_id}")]]
            ),
        )
    else:
        await query.message.reply_text(
            "Telegram guruhi ulangan. Tasdiqlangan ishtirokchilarga "
            "24 soat amal qiluvchi, bir kishilik taklif havolasi yuboriladi.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ Boshqaruvga qaytish", callback_data=f"room_manage:{room_id}")]]
            ),
        )


async def room_status_prompt_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    _, action, room_id_text = query.data.split(":")
    room_id = int(room_id_text)
    room = database.get_room(room_id)
    if room is None:
        await query.message.reply_text("Xona topilmadi.")
    elif room["creator_id"] != query.from_user.id:
        await query.message.reply_text("Faqat tashkilotchi xonani yopishi mumkin.")
    else:
        action_uz = "yopish" if action == "close" else "bekor qilish"
        await query.message.reply_text(
            f"Xonani {action_uz}ni tasdiqlaysizmi? Kutilayotgan so'rovlar bekor qilinadi.",
            reply_markup=InlineKeyboardMarkup(
                [[
                    InlineKeyboardButton(
                        "Tasdiqlash",
                        callback_data=f"room_status:{action}:{room_id}",
                    ),
                    InlineKeyboardButton(
                        "Ortga", callback_data=f"room_manage:{room_id}"
                    ),
                ]]
            ),
        )


async def room_status_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    _, action, room_id_text = query.data.split(":")
    outcome = database.set_room_status(
        int(room_id_text),
        query.from_user.id,
        "closed" if action == "close" else "cancelled",
    )
    messages = {
        "updated": "Xona holati yangilandi. Kutilayotgan so'rovlar bekor qilindi.",
        "forbidden": "Faqat xona tashkilotchisi bu amalni bajarishi mumkin.",
        "missing": "Xona topilmadi.",
        "already_closed": "Xona avval yopilgan yoki bekor qilingan.",
    }
    await query.message.reply_text(messages[outcome])


async def room_edit_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    room_id = int(query.data.partition(":")[2])
    room = database.get_room(room_id)
    if room is None:
        await query.message.reply_text("Xona topilmadi.")
    elif room["creator_id"] != query.from_user.id:
        await query.message.reply_text("Faqat xona tashkilotchisi ma'lumotni tahrirlashi mumkin.")
    else:
        await query.message.reply_text(
            "Qaysi ma'lumotni tahrirlaysiz?",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("Sarlavha", callback_data=f"room_field:{room_id}:title"),
                        InlineKeyboardButton("Vaqt", callback_data=f"room_field:{room_id}:starts_at"),
                    ],
                    [
                        InlineKeyboardButton("Sig'im", callback_data=f"room_field:{room_id}:capacity"),
                        InlineKeyboardButton("Tavsif", callback_data=f"room_field:{room_id}:note"),
                    ],
                    [InlineKeyboardButton("⬅️ Boshqaruvga qaytish", callback_data=f"room_manage:{room_id}")],
                ]
            ),
        )


async def room_edit_field_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    await query.answer()
    _, room_id_text, field = query.data.split(":")
    room_id = int(room_id_text)
    room = database.get_room(room_id)
    if room is None or room["creator_id"] != query.from_user.id:
        await query.message.reply_text("Xonani tahrirlash huquqingiz yo'q.")
        return ConversationHandler.END
    context.user_data["room_edit_id"] = room_id
    context.user_data["room_edit_field"] = field
    prompts = {
        "title": "Yangi sarlavhani yuboring (1–100 belgi):",
        "starts_at": "Yangi vaqtni YYYY-MM-DD HH:MM formatida yuboring:",
        "capacity": "Yangi sig'imni 1–30 oralig'ida yuboring:",
        "note": "Yangi tavsifni yuboring (o'chirish uchun -):",
    }
    await query.message.reply_text(prompts[field])
    return ROOM_EDIT_VALUE


async def room_edit_value_received(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    value = update.effective_message.text.strip()
    room_id = context.user_data.get("room_edit_id")
    field = context.user_data.get("room_edit_field")
    if field == "title":
        if not value or len(value) > 100:
            await update.effective_message.reply_text("Sarlavha 1–100 belgi bo'lishi kerak.")
            return ROOM_EDIT_VALUE
    elif field == "starts_at":
        try:
            parsed = datetime.strptime(value, "%Y-%m-%d %H:%M")
        except ValueError:
            await update.effective_message.reply_text("YYYY-MM-DD HH:MM formatidan foydalaning.")
            return ROOM_EDIT_VALUE
        if parsed <= datetime.now():
            await update.effective_message.reply_text("Kelajakdagi vaqtni tanlang.")
            return ROOM_EDIT_VALUE
        value = parsed.isoformat(timespec="minutes")
    elif field == "capacity":
        if not value.isdigit() or not 1 <= int(value) <= 30:
            await update.effective_message.reply_text("Sig'im 1–30 oralig'ida bo'lishi kerak.")
            return ROOM_EDIT_VALUE
        value = int(value)
    elif field == "note":
        if len(value) > 250:
            await update.effective_message.reply_text("Tavsif 250 belgidan oshmasin.")
            return ROOM_EDIT_VALUE
        value = "" if value == "-" else value
    outcome = database.update_room(room_id, update.effective_user.id, field, value)
    messages = {
        "updated": "Xona ma'lumoti saqlandi.",
        "forbidden": "Faqat xona tashkilotchisi tahrirlashi mumkin.",
        "missing": "Xona topilmadi.",
        "capacity_too_small": "Sig'im tasdiqlangan ishtirokchilar sonidan kam bo'lmasligi kerak.",
    }
    context.user_data.pop("room_edit_id", None)
    context.user_data.pop("room_edit_field", None)
    await update.effective_message.reply_text(messages[outcome])
    return ConversationHandler.END


async def connect_room_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if chat.type not in {"group", "supergroup"}:
        await update.effective_message.reply_text(
            "Bu buyruqni ulanadigan Telegram guruhining ichida yuboring."
        )
        return
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Foydalanish: /connectroom XONA_ID")
        return
    try:
        bot_member = await context.bot.get_chat_member(chat.id, context.bot.id)
    except TelegramError:
        logger.exception("Could not inspect bot permissions in room chat %s", chat.id)
        await update.effective_message.reply_text("Bot ruxsatlarini tekshirib bo'lmadi.")
        return
    if (
        bot_member.status != "administrator"
        or not getattr(bot_member, "can_invite_users", False)
    ):
        await update.effective_message.reply_text(
            "Bot guruh administratori bo'lishi va foydalanuvchilarni taklif qilish "
            "ruxsatiga ega bo'lishi kerak."
        )
        return
    outcome = database.set_room_chat(
        int(context.args[0]), user.id, chat.id
    )
    messages = {
        "connected": "Guruh xona bilan muvaffaqiyatli ulandi.",
        "forbidden": "Faqat xona tashkilotchisi guruhni ulashi mumkin.",
        "missing": "Xona topilmadi.",
        "chat_in_use": "Bu guruh boshqa xonaga ulangan.",
    }
    await update.effective_message.reply_text(messages[outcome])


async def new_room_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if database.get_user_profile(update.effective_user.id) is None:
        await update.effective_message.reply_text(
            "Xona ochishdan oldin profilni to'ldiring.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("Profilni to'ldirish", callback_data="profile:start")]]
            ),
        )
        return ConversationHandler.END
    cafes = database.list_cafes()
    if not cafes:
        await update.effective_message.reply_text("Tanlash uchun kafe hali yo'q.")
        return ConversationHandler.END
    buttons = [
        [InlineKeyboardButton(f"#{cafe['id']} {cafe['name']}", callback_data=f"room_cafe:{cafe['id']}")]
        for cafe in cafes[:30]
    ]
    await update.effective_message.reply_text(
        "Uchrashuv kafesini tanlang:", reply_markup=InlineKeyboardMarkup(buttons)
    )
    return SELECT_CAFE


async def select_room_cafe(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    if database.get_user_profile(query.from_user.id) is None:
        await query.message.reply_text(
            "Xona ochishdan oldin profilni to'ldiring.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("Profilni to'ldirish", callback_data="profile:start")]]
            ),
        )
        return ConversationHandler.END
    cafe_id = int(query.data.partition(":")[2])
    cafe = database.get_cafe(cafe_id)
    if cafe is None:
        await query.message.reply_text("Kafe mavjud emas. /newroom buyrug'i bilan qayta boshlang.")
        return ConversationHandler.END
    context.user_data["room_cafe_id"] = cafe_id
    await query.message.reply_text(
        f"Uchrashuv kafesi: {cafe['name']}\n"
        "Xona sarlavhasini yuboring (1–100 belgi):"
    )
    return ROOM_TITLE


async def room_title(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    value = update.effective_message.text.strip()
    if not value or len(value) > 100:
        await update.effective_message.reply_text("Sarlavha 1–100 belgi bo'lishi kerak.")
        return ROOM_TITLE
    context.user_data["room_title"] = value
    await update.effective_message.reply_text(
        "Sana va vaqtni YYYY-MM-DD HH:MM formatida, kafe mahalliy vaqti bilan yuboring:"
    )
    return ROOM_TIME


async def room_time(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    try:
        starts_at = datetime.strptime(update.effective_message.text.strip(), "%Y-%m-%d %H:%M")
    except ValueError:
        await update.effective_message.reply_text(
            "YYYY-MM-DD HH:MM formatidan foydalaning, masalan 2026-12-30 18:30."
        )
        return ROOM_TIME
    if starts_at <= datetime.now():
        await update.effective_message.reply_text("Kelajakdagi vaqtni tanlang.")
        return ROOM_TIME
    context.user_data["room_starts_at"] = starts_at
    await update.effective_message.reply_text("Jami sig'imni, o'zingiz bilan birga, yuboring (1–30):")
    return ROOM_CAPACITY


async def room_capacity(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    value = update.effective_message.text.strip()
    if not value.isdigit() or not 1 <= int(value) <= 30:
        await update.effective_message.reply_text("1 dan 30 gacha butun son yuboring.")
        return ROOM_CAPACITY
    context.user_data["room_capacity"] = int(value)
    await update.effective_message.reply_text("Xona tavsifini yuboring yoki bo'sh qoldirish uchun - yuboring.")
    return ROOM_NOTE


async def room_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    note = update.effective_message.text.strip()
    if len(note) > 250:
        await update.effective_message.reply_text("Tavsif 250 belgidan oshmasin.")
        return ROOM_NOTE
    room_id = database.create_room(
        cafe_id=context.user_data.pop("room_cafe_id"),
        creator_id=update.effective_user.id,
        starts_at=context.user_data.pop("room_starts_at"),
        capacity=context.user_data.pop("room_capacity"),
        note="" if note == "-" else note,
        title=context.user_data.pop("room_title"),
    )
    if room_id is None:
        await update.effective_message.reply_text("Kafe topilmadi. Qaytadan boshlang.")
    else:
        await update.effective_message.reply_text(
            f"Uchrashuv xonasi #{room_id} yaratildi. Boshqarish uchun "
            "Uchrashuv xonalari → Men ochgan xonalar bo'limiga o'ting."
        )
    return ConversationHandler.END


async def cancel_room(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    for key in (
        "room_cafe_id",
        "room_title",
        "room_starts_at",
        "room_capacity",
        "room_edit_id",
        "room_edit_field",
        "reservation_cafe_id",
        "reservation_starts_at",
        "reservation_party_size",
    ):
        context.user_data.pop(key, None)
    await update.effective_message.reply_text("Xona yaratish bekor qilindi.")
    return ConversationHandler.END


async def join_room_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    room_id = int(query.data.partition(":")[2])
    room = database.get_room(room_id)
    if room is None:
        await query.answer("Xona topilmadi.", show_alert=True)
        return
    if room["display_status"] != "open":
        await query.answer("Bu xona endi ochiq emas.", show_alert=True)
        return
    if room["member_count"] >= room["capacity"]:
        await query.answer("Xona to'lgan, qo'shilish yopildi.", show_alert=True)
        try:
            await query.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Batafsil", callback_data=f"room_view:{room_id}")]]
                )
            )
        except TelegramError:
            logger.exception("Could not remove the join button from full room %s", room_id)
        return
    await query.answer()
    profile = database.get_user_profile(query.from_user.id)
    if profile is None:
        try:
            await context.bot.send_message(
                chat_id=query.from_user.id,
                text="Xonaga so'rov yuborishdan oldin profilingizni to'ldiring.",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Profilni to'ldirish", callback_data="profile:start")]]
                ),
            )
        except TelegramError:
            logger.exception("Could not privately prompt user %s to create a profile", query.from_user.id)
            await query.message.reply_text(
                "Profil to'ldirish uchun avval bot bilan shaxsiy chatni ochib /start yuboring."
            )
        return
    shared = ["to'liq ism va profil rasmi"]
    if profile["show_age"]:
        shared.append("yosh")
    if profile["show_about"]:
        shared.append("bio")
    if profile["show_interests"]:
        shared.append("qiziqishlar")
    if profile["show_gender"] and profile["gender"] != "prefer_not_to_say":
        shared.append("jins")
    if profile["show_username"] and profile["username"]:
        shared.append("Telegram username")
    try:
        await context.bot.send_message(
            chat_id=query.from_user.id,
            text=(
                "Qo'shilish so'rovini yuborsangiz, quyidagi profil ma'lumotlari "
                f"xona tashkilotchisiga ko'rsatiladi: {', '.join(shared)}. "
                "Jins faqat ko'rsatishga rozilik bergan bo'lsangiz ulashiladi."
            ),
            reply_markup=InlineKeyboardMarkup(
                [[
                    InlineKeyboardButton("So'rov yuborish", callback_data=f"join_confirm:{room_id}"),
                    InlineKeyboardButton("Bekor qilish", callback_data=f"join_cancel:{room_id}"),
                ]]
            ),
        )
    except TelegramError:
        logger.exception("Could not privately send join-request consent to %s", query.from_user.id)
        await query.message.reply_text(
            "So'rovni yuborish uchun avval bot bilan shaxsiy chatni ochib /start yuboring."
        )


async def room_discovery_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    if query.data == "rd:restart":
        await start_room_discovery(query.message, query.from_user.id, context)
        return

    _, action, session_id, room_id_text = query.data.split(":")
    room_id = int(room_id_text)
    if (
        context.user_data.get("room_discovery_session_id") != session_id
        or context.user_data.get("room_discovery_room_id") != room_id
    ):
        await edit_discovery_message(
            query.message,
            "Bu qidiruv sessiyasi eskirgan. Qaytadan qidirishni boshlang.",
            discovery_empty_keyboard(),
        )
        return

    if action == "skip":
        outcome = database.record_room_discovery_action(
            query.from_user.id, room_id, session_id, "SKIPPED"
        )
        if outcome != "recorded":
            logger.warning("Could not mark room %s as skipped: %s", room_id, outcome)
            await edit_discovery_message(
                query.message,
                "Bu xona allaqachon ko‘rib chiqilgan.",
                discovery_empty_keyboard(),
            )
            return
        await show_next_discovery_room(
            query.message, query.from_user.id, context, session_id
        )
        return

    outcome = database.create_join_request(room_id, query.from_user.id)
    if outcome == "profile_required":
        await edit_discovery_message(
            query.message,
            "Qo‘shilish so‘rovi uchun avval profilingizni to‘ldiring. "
            "Profilni to‘ldirgach, qidiruvni yangidan boshlang.",
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("Profilni to‘ldirish", callback_data="profile:start")],
                    [InlineKeyboardButton("Qaytadan qidirish", callback_data="rd:restart")],
                    [InlineKeyboardButton("Asosiy menyu", callback_data="nav:main")],
                ]
            ),
        )
        return

    if outcome in {"pending", "already_pending"}:
        history_action = "JOIN_REQUESTED"
        notice = (
            "So‘rovingiz yuborildi. Tashkilotchi tasdiqlamaguncha xonaga qo‘shilmaysiz."
            if outcome == "pending"
            else "Bu xona uchun so‘rovingiz allaqachon kutilmoqda."
        )
        if outcome == "pending" and not await notify_room_organizer(
            context, room_id, query.from_user.id
        ):
            notice += (
                " Tashkilotchiga bot orqali xabar yetkazilmadi; u botni ochib /start "
                "yuborishi kerak."
            )
    else:
        history_action = "SKIPPED"
        notice = {
            "already_joined": "Siz bu xonaga allaqachon qo‘shilgansiz.",
            "full": "Xona sig‘imi to‘ldi.",
            "closed": "Xona endi ochiq emas.",
            "missing": "Xona topilmadi.",
        }.get(outcome, "So‘rov yuborilmadi.")

    history_outcome = database.record_room_discovery_action(
        query.from_user.id, room_id, session_id, history_action
    )
    if history_outcome != "recorded":
        logger.warning(
            "Could not record discovery action %s for room %s: %s",
            history_action,
            room_id,
            history_outcome,
        )
    await show_next_discovery_room(
        query.message, query.from_user.id, context, session_id, notice
    )


async def join_request_confirm_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    room_id = int(query.data.partition(":")[2])
    outcome = database.create_join_request(room_id, query.from_user.id)
    messages = {
        "pending": (
            "So'rovingiz tashkilotchiga yuborildi. Holati: kutilmoqda. "
            "Tashkilotchi tasdiqlamaguncha xonaga qo'shilmaysiz."
        ),
        "already_pending": "Bu xona uchun so'rovingiz allaqachon kutilmoqda.",
        "already_joined": "Siz bu xonada allaqachon tasdiqlangan ishtirokchisiz.",
        "full": "Xonada bo'sh joy qolmagan.",
        "closed": "Bu xona endi ochiq emas.",
        "missing": "Xona topilmadi.",
        "profile_required": "Avval profilingizni to'ldiring.",
    }
    if outcome != "pending":
        await query.edit_message_text(messages[outcome])
        return
    request_id = database.get_pending_join_request_id(room_id, query.from_user.id)
    notified = await notify_room_organizer(context, room_id, query.from_user.id)
    text = messages[outcome]
    if not notified:
        text += "\nTashkilotchiga bot orqali xabar yetkazilmadi; u botni ochib /start yuborishi kerak."
    await query.edit_message_text(
        text,
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton(
                "So'rovni bekor qilish", callback_data=f"join_cancel_request:{request_id}"
            )]]
        ) if request_id is not None else None,
    )


async def join_cancel_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    if query.data.startswith("join_cancel_request:"):
        request_id = int(query.data.partition(":")[2])
        outcome = database.cancel_join_request(request_id, query.from_user.id)
        await query.edit_message_text(
            "So'rov bekor qilindi."
            if outcome == "cancelled"
            else "So'rovni bekor qilib bo'lmadi; holati allaqachon o'zgargan."
        )
    else:
        await query.edit_message_text("So'rov yuborilmadi.")


async def join_decision_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    _, decision, request_id_text = query.data.split(":")
    request_id = int(request_id_text)
    before = database.get_join_request(request_id, query.from_user.id)
    if before is None:
        await query.message.reply_text("So'rov topilmadi yoki uni boshqarish huquqingiz yo'q.")
        return
    outcome = (
        database.approve_join_request(request_id, query.from_user.id)
        if decision == "approve"
        else database.reject_join_request(request_id, query.from_user.id)
    )
    if outcome not in {"approved", "rejected"}:
        messages = {
            "forbidden": "Faqat xona tashkilotchisi qaror qabul qilishi mumkin.",
            "missing": "So'rov topilmadi.",
            "already_decided": "Bu so'rov bo'yicha qaror qabul qilingan.",
            "full": "Xona sig'imi to'lgan; so'rov tasdiqlanmadi.",
            "closed": "Xona yopilgan; so'rov tasdiqlanmadi.",
        }
        await query.message.reply_text(messages.get(outcome, "So'rovni yangilab bo'lmadi."))
        return
    action_uz = "tasdiqlandi" if outcome == "approved" else "rad etildi"
    await query.edit_message_caption(
        caption=(query.message.caption or "") + f"\n\nSo'rov {action_uz}.",
        reply_markup=None,
    )
    try:
        if outcome == "approved" and before["telegram_chat_id"] is not None:
            invite = await context.bot.create_chat_invite_link(
                chat_id=before["telegram_chat_id"],
                member_limit=1,
                expire_date=datetime.now(timezone.utc) + timedelta(hours=24),
            )
            applicant_text = (
                f"Xonaga qo'shilish so'rovingiz tasdiqlandi.\n"
                f"24 soat amal qiladigan shaxsiy taklif havolasi: {invite.invite_link}"
            )
        elif outcome == "approved":
            applicant_text = (
                "Xonaga qo'shilish so'rovingiz tasdiqlandi. "
                "Tashkilotchi hali Telegram guruhini ulmagan."
            )
        else:
            applicant_text = "Xonaga qo'shilish so'rovingiz rad etildi."
        await context.bot.send_message(
            chat_id=before["requester_user_id"], text=applicant_text
        )
    except TelegramError:
        logger.exception("Could not notify applicant about request %s", request_id)
        await query.message.reply_text(
            "Qaror saqlandi, lekin arizachiga xabar yoki taklif havolasi yetkazilmadi."
        )


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Unhandled bot error while processing update", exc_info=context.error)


def build_application(token: str) -> Application:
    application = Application.builder().token(token).build()
    room_conversation = ConversationHandler(
        entry_points=[
            CommandHandler("newroom", new_room_start),
            MessageHandler(filters.Regex("^Yangi xona$"), new_room_start),
            CallbackQueryHandler(select_room_cafe, pattern=r"^room_cafe:\d+$"),
        ],
        states={
            SELECT_CAFE: [CallbackQueryHandler(select_room_cafe, pattern=r"^room_cafe:\d+$")],
            ROOM_TITLE: [MessageHandler(filters.TEXT & ~filters.COMMAND, room_title)],
            ROOM_TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, room_time)],
            ROOM_CAPACITY: [MessageHandler(filters.TEXT & ~filters.COMMAND, room_capacity)],
            ROOM_NOTE: [MessageHandler(filters.TEXT & ~filters.COMMAND, room_note)],
        },
        fallbacks=[CommandHandler("cancel", cancel_room)],
        allow_reentry=True,
    )
    for command, handler in (
        ("start", start),
        ("help", help_command),
        ("cafes", cafes_command),
        ("cafe", cafe_command),
        ("best", best_command),
        ("nearby", nearby_command),
        ("rate", rate_command),
        ("comment", comment_command),
        ("addcafe", add_cafe_command),
        ("setoccupancy", set_occupancy_command),
        ("grantmanager", grant_manager_command),
        ("rooms", rooms_command),
        ("myreservations", my_reservations_command),
        ("pendingreservations", pending_reservations_command),
    ):
        application.add_handler(CommandHandler(command, handler))
    application.add_handler(CommandHandler("menu", menu_command))
    profile_conversation = ConversationHandler(
        entry_points=[
            CommandHandler("myprofile", my_profile_command),
            MessageHandler(filters.Regex("^Mening profilim$"), my_profile_command),
            CallbackQueryHandler(profile_start, pattern=r"^profile:start$"),
            CallbackQueryHandler(
                profile_action_callback, pattern=r"^profile:(edit|toggle):[a-z_]+$"
            ),
            CallbackQueryHandler(
                profile_share_callback, pattern=r"^profile_share:(enable|cancel)$"
            ),
        ],
        states={
            PROFILE_PHOTO: [MessageHandler(filters.PHOTO, profile_photo_received)],
            PROFILE_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, profile_name_received)],
            PROFILE_AGE: [MessageHandler(filters.TEXT & ~filters.COMMAND, profile_age_received)],
            PROFILE_GENDER: [
                CallbackQueryHandler(profile_gender_selected, pattern=r"^profile_gender:[a-z_]+$")
            ],
            PROFILE_ABOUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, profile_about_received)],
            PROFILE_INTERESTS: [
                CallbackQueryHandler(profile_interest_callback, pattern=r"^profile_interest:[a-z]+$")
            ],
            PROFILE_CONFIRM: [
                CallbackQueryHandler(
                    profile_confirm_callback, pattern=r"^profile:(confirm|restart)$"
                )
            ],
            PROFILE_EDIT_TEXT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, profile_edit_text_received)
            ],
            PROFILE_EDIT_AGE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, profile_edit_age_received)
            ],
            PROFILE_EDIT_PHOTO: [
                MessageHandler(filters.PHOTO, profile_edit_photo_received)
            ],
            PROFILE_EDIT_GENDER: [
                CallbackQueryHandler(profile_gender_selected, pattern=r"^profile_gender:[a-z_]+$")
            ],
            PROFILE_EDIT_INTERESTS: [
                CallbackQueryHandler(profile_interest_callback, pattern=r"^profile_interest:[a-z]+$")
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_profile)],
        allow_reentry=True,
    )
    application.add_handler(profile_conversation)
    application.add_handler(room_conversation)
    room_edit_conversation = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(room_edit_field_callback, pattern=r"^room_field:\d+:(title|starts_at|capacity|note)$")
        ],
        states={
            ROOM_EDIT_VALUE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, room_edit_value_received)
            ]
        },
        fallbacks=[CommandHandler("cancel", cancel_room)],
        allow_reentry=True,
    )
    application.add_handler(room_edit_conversation)
    reservation_conversation = ConversationHandler(
        entry_points=[
            CommandHandler("reserve", reserve_start),
            MessageHandler(filters.Regex("^Bron qilish$"), reserve_start),
            CallbackQueryHandler(
                select_reservation_cafe, pattern=r"^reserve_cafe:\d+$"
            ),
        ],
        states={
            RESERVE_CAFE: [
                CallbackQueryHandler(select_reservation_cafe, pattern=r"^reserve_cafe:\d+$")
            ],
            RESERVE_TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, reservation_time)],
            RESERVE_PARTY_SIZE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, reservation_party_size)
            ],
            RESERVE_NOTE: [MessageHandler(filters.TEXT & ~filters.COMMAND, reservation_note)],
        },
        fallbacks=[CommandHandler("cancel", cancel_room)],
        allow_reentry=True,
    )
    application.add_handler(reservation_conversation)
    application.add_handler(
        CallbackQueryHandler(
            cafes_category_callback,
            pattern=r"^cafes:(all|best|nearby|search|page:\d+)$",
        )
    )
    application.add_handler(
        CallbackQueryHandler(cafe_detail_callback, pattern=r"^cafe_detail:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(cafe_location_callback, pattern=r"^cafe_location:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(cafe_review_callback, pattern=r"^cafe_review:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(cafe_rooms_callback, pattern=r"^cafe_rooms:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(room_detail_callback, pattern=r"^room_view:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(
            rooms_menu_callback, pattern=r"^rooms:(all|created|joined|menu)$"
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            room_discovery_callback,
            pattern=r"^rd:(?:(join|skip):[a-f0-9]{32}:\d+|restart)$",
        )
    )
    application.add_handler(
        CallbackQueryHandler(room_management_callback, pattern=r"^room_manage:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(room_requests_callback, pattern=r"^room_requests:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(room_members_callback, pattern=r"^room_members:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(
            room_member_remove_callback, pattern=r"^room_member_remove:\d+:\d+$"
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            room_member_leave_callback, pattern=r"^room_member_leave:\d+$"
        )
    )
    application.add_handler(
        CallbackQueryHandler(room_chat_callback, pattern=r"^room_chat:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(room_edit_callback, pattern=r"^room_edit:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(room_status_prompt_callback, pattern=r"^room:(close|cancel):\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(room_status_callback, pattern=r"^room_status:(close|cancel):\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(public_profile_callback, pattern=r"^room_profile:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(join_request_confirm_callback, pattern=r"^join_confirm:\d+$")
    )
    application.add_handler(
        CallbackQueryHandler(join_cancel_callback, pattern=r"^join_cancel(:\d+|_request:\d+)$")
    )
    application.add_handler(
        CallbackQueryHandler(join_decision_callback, pattern=r"^join_decision:(approve|reject):\d+$")
    )
    application.add_handler(CallbackQueryHandler(join_room_callback, pattern=r"^room_join:\d+$"))
    application.add_handler(CommandHandler("connectroom", connect_room_command))
    application.add_handler(
        CallbackQueryHandler(
            reservation_decision_callback, pattern=r"^reservation:(approve|decline):\d+$"
        )
    )
    application.add_handler(
        CallbackQueryHandler(navigation_callback, pattern=r"^nav:(main|cafes)$")
    )
    application.add_handler(
        CallbackQueryHandler(remove_legacy_menu_markup, pattern=r"^menu:")
    )
    application.add_handler(MessageHandler(filters.LOCATION, location_handler))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, text_menu_handler)
    )
    application.add_error_handler(error_handler)
    return application


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("Set the TELEGRAM_BOT_TOKEN environment variable before starting the bot.")
    application = build_application(token)
    logger.info("Starting cafe discovery Telegram bot")
    application.run_polling()


if __name__ == "__main__":
    main()
