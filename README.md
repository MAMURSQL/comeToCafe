# Cafe meetup Telegram bot

A local Python starter bot for browsing cafe listings, menus, ratings/comments,
manager-reported occupancy, nearby cafes, meetup rooms, and manager-reviewed
table reservation requests.

## Setup

1. Create a bot with Telegram's `@BotFather` and copy its token.
2. Install Python 3.10 or newer.
3. In this folder, run:

   ```powershell
   python -m pip install -r requirements.txt
   $env:TELEGRAM_BOT_TOKEN = "your-token"
   $env:CAFE_BOT_OWNER_IDS = "your-numeric-telegram-user-id"
   python bot.py
   ```

   Keep the token private; do not put it in source code or share it. The owner
   ID is optional, but setting it enables `/grantmanager`.

The SQLite database is created as `cafes.sqlite3` in this folder. Set
`CAFE_BOT_DB` to use another database path. The bot uses Telegram long polling,
so it runs while this computer and process are on.

## First steps

- The configured owner can grant cafe managers with `/grantmanager USER_ID`.
- A manager adds a cafe with:
  `/addcafe Name | Address | latitude | longitude | menu item 1; menu item 2 | photo_url`
- Managers keep occupancy current with `/setoccupancy CAFE_ID quiet|moderate|busy|full`.
- The main keyboard has four buttons: **Kafelar**, **Uchrashuv xonalari**,
  **Mening bronlarim**, and **Yordam**. The cafe section provides all, best-rated,
  nearby, and name/address search filters. Selecting a cafe shows its details and
  actions to reserve, create a cafe-specific room, browse that cafe's rooms, or
  view its menu and ratings.
- Users can also browse cafes with `/cafes [search]`, `/nearby`, and `/best`; add
  feedback with `/rate ID 1-5 [comment]` or `/comment ID comment`.
- Users create meetup rooms from a cafe's details (or with `/newroom`) and view
  available rooms using the main-menu **Uchrashuv xonalari** button or `/rooms`.
  Open rooms are discovered one at a time with **Qo‘shilish** and **Keyingisi**
  actions; each card shows progress, cafe, time, capacity, and status. Joining
  sends a pending request to the organizer and advances to the next room.
  Skipped or requested rooms are not repeated in that discovery session.
  **Qaytadan qidirish** starts a fresh session, while pending requests remain
  pending and are still excluded from discovery.
  Room times are interpreted as local time at the selected cafe; timezone
  conversion is not included in this starter.
- **Uchrashuv xonalari** contains open rooms, **Men ochgan xonalar**,
  **Men qo'shilgan xonalar**, and **Mening profilim**. Creators can edit their
  rooms, inspect pending requests and approved participants, or close/cancel a
  room. Closing a room retains its history and cancels pending requests.
- Room details show the organizer's profile only when it is public, and only
  show age, bio, interests, or username when the organizer permits each field.
  The **Qatnashchilar** list is restricted to the organizer and approved room
  members; pending and rejected applicants cannot open it. Members can leave,
  and the organizer can remove a member, which revokes access to future
  participant-list requests.
- A user must complete `/myprofile` before creating a room or requesting to
  join one. The profile stores a Telegram photo file ID (not a downloaded
  image), name, age, gender, biography, interests, and available username.
  Profiles are private by default. The user can make a profile public and
  control visibility of age, gender, biography, interests, and Telegram
  username; no profile
  location is collected. A join request explicitly tells the applicant which
  enabled profile fields will be shared with that room's organizer. Gender is
  hidden by default and is never shown when the user selects “prefer not to
  say”. Only the organizer can view pending applicants' private details.
- Room participants can separately enable **Telegram ma'lumotlarimni xona
  qatnashchilariga ko'rsatish** in `/myprofile`. It is off by default and
  requires confirmation. Only opted-in members' names and profile photos are
  shown in the approved-members list; usernames and `t.me` links also require
  the existing username-visibility setting and an available username. The bot
  does not request, store, or share phone numbers. Information already
  delivered in Telegram messages cannot be forcibly recalled.
- No minimum age is enforced. The bot validates age as a number from 1 to 120;
  **18+ is recommended for offline meetups**. A deployment that chooses an
  age restriction must add and document an explicit policy before enabling it.
- New join requests remain pending until the room creator approves or rejects
  them. Only approval adds a new row to `room_members`; existing membership
  rows are retained as approved participants. The creator can create or connect
  a Telegram group by adding the bot as an administrator with invite permission
  and sending `/connectroom ROOM_ID` inside that group. After approval, the bot
  sends a one-person invite link that expires after 24 hours. Telegram invite
  links are not cryptographically bound to a named user; the member limit and
  expiration reduce, but do not eliminate, forwarding risk. If no group is
  connected, approvals still work and the applicant is told that chat access
  has not been configured. SQLite also blocks new non-creator memberships
  unless an active approved request exists. Leaving or organizer removal
  revokes that approval's active membership grant without deleting its history.
- The SQLite migration is additive and runs when the database initializes. It
  does not delete or rewrite cafe, reservation, room, or `room_members` rows.
  It adds `rooms.title` and `rooms.telegram_chat_id`, reuses the existing
  `rooms.note` as the room description, and creates `user_profiles`,
  `join_requests`, and `room_discovery_history` with constraints and indexes.
  It also adds `user_profiles.share_room_contacts`, defaulting to disabled for
  existing profiles, and `join_requests.revoked_at` to track ended approvals.
  Existing room members are treated as already approved; reservations and their
  statuses are untouched.
- Users request a table with `/reserve`, choosing a cafe, time, party size, and
  optional note. Requests stay pending until a manager approves or declines
  them; users can check status with `/myreservations`. Managers receive
  decision buttons and can review outstanding requests with `/pendingreservations`.
  Managers should open the bot and send `/start` once so Telegram allows the bot
  to message them about new requests.

Occupancy is a manager-provided status, not a sensor reading. Cafe listings and
menus are entered by managers because no external listing provider has been
chosen. Reservation approval is a manual confirmation, not a live availability
check or a guarantee against double-booking; managers should verify availability
with the cafe before approving. The SQLite database is intended for a small
single-process starter; a public deployment should add moderation, backups, and
an appropriate hosting/database setup.

## Test

Run `python -m unittest -v` from this folder.
