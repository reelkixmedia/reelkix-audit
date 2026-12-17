# Connect the Reelkix Instagram (one time, on the PC)

When this is done, answers to the messages you send from the Reelkix Instagram show up under **Replies** on the
Messages page, your phone gets a notification for each one (the same ntfy app as the sale alerts), and you answer
from that page. Facebook answers stay in Messenger: Facebook lets no tool read a personal account's messages.

About 15 minutes, plus Meta's review.

## 1. Instagram: business account, linked to the Facebook Page
1. Instagram app, signed in as **reelkixmedia**: Profile > menu > **Account type and tools** > switch to a
   **Business** (or Creator) account, if it isn't one already.
2. Link it to the Reelkix Facebook Page: on Facebook, open the Page > **Settings** > **Linked accounts** > Instagram > Connect.
3. Instagram app: Settings > **Messages and story replies** > **Message controls** > **Connected tools** > turn on
   **Allow access to messages**.

## 2. Meta app (free)
1. Go to **developers.facebook.com**, sign in with your Facebook, **My Apps** > **Create app**.
   Use case: **Other** > type **Business**. Name: Reelkix Messages.
2. In the app: **Add product** > **Messenger** > Set up. Then **Instagram** > set up "API with Facebook login".
3. **App settings > Basic**: Privacy policy URL `https://reelkix.com/privacy`, Terms `https://reelkix.com/terms`,
   User data deletion URL `https://reelkix-audit.onrender.com/delete-my-data`, an app icon, category Business. Save.

## 3. The token
1. Open **developers.facebook.com/tools/explorer**. Top right: pick your app, then **User Token**.
2. Add these permissions: `pages_show_list`, `pages_read_engagement`, `pages_manage_metadata`, `pages_messaging`,
   `instagram_basic`, `instagram_manage_messages`, `instagram_manage_comments`, `business_management`.
3. **Generate Access Token**, allow the Reelkix Page and Instagram. Copy the token.
4. In PowerShell, in the Audit System folder:

       py -3.11 scripts/connect_instagram.py

   Paste the App ID, the App secret and the token when it asks. It saves them where the engine reads them and shows
   none of them.

## 4. Meta's review
Until Meta approves the app, it only sees messages from people who have a role on it (you). For businesses' answers:
**App Review > Permissions and features** > ask for **Advanced Access** to `instagram_manage_messages`,
`pages_messaging` and `instagram_basic`. Meta asks for a short screen recording of the Replies tab and may ask to
verify the business. When it's approved, switch the app to **Live** at the top of the app page.

Until then, answers still reach you in the Instagram app as usual.
