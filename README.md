# S2NEX_CF Telegram bot

Telegram storefront bot built with Python + aiogram 3.

## Features
- Main menu: FREE ANDROID, FREE IOS, BUY CHEAT, support.
- Subscription gate for catalog and downloads.
- Admin-only product management: add Android/iOS/paid products, upload document files, set descriptions and prices, list and deactivate products.
- Admin approval flow for manual receipt-based orders.
- SQLite storage; Telegram file_id is stored instead of copying APKs to the repository.
- Additional admin grants.

## Setup
1. Create a Telegram bot with @BotFather and revoke any token that was previously shared in a chat. Never commit a bot token.
2. Copy `.env.example` values into your hosting provider's environment/secrets settings.
3. Set `BOT_TOKEN` to the newly generated token.
4. Set `CHANNEL_ID` to the private channel's numeric chat ID (usually starts with `-100`). The bot must be added to that channel as an administrator so it can check membership. An invite link alone is not a channel ID.
5. Set `SUPPORT_USERNAME`.
6. Install dependencies with `pip install -r requirements.txt`.
7. Start with `python bot.py`.

## Hosting notes
Run as a persistent worker/process. The SQLite database file must live on persistent storage; ephemeral filesystems can erase products and orders after redeploy/restart. For multi-instance hosting, replace SQLite with PostgreSQL.

## Payments
The current version implements manual receipt submission and admin approval. Platega, RollyPay and YooMoney are listed as planned integration points but are **not yet live/automatic**. Each provider requires merchant credentials and integration against its current API/webhook specification. Do not mark an order paid based only on a user message or screenshot.

## Product files
Upload product files to the bot through the admin flow as Telegram documents. Telegram returns a file_id, which is stored in SQLite. Files are delivered to buyers by the bot after the required subscription/payment checks.

## Admin
The initial owner ID is configured by `ADMIN_ID` (default: `6780071717`). Use `/admin` in the bot.
