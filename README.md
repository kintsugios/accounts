# kintsugios-accounts

iCloud in KintsugiOS: the service behind the iCloud page of the System Settings. It connects the
calendars, contacts, mailbox, iCloud Drive and photos of an Apple Account. A prototype.

Apple and iCloud are trademarks of Apple Inc. KintsugiOS is not affiliated with Apple. This repository
contains neither code nor artwork by Apple.

## Structure

**Settings page → D-Bus service → Evolution Data Server (EDS) → iCloud**

| Part | File | Task |
|---|---|---|
| Settings page | `settings/cs_icloud.py` | User interface for Cinnamon (`cinnamon-settings icloud`). The one for Cutefish is in [cutefish](https://github.com/kintsugios/cutefish), `patches/settings/0102-icloud.patch`. Both only talk to the D-Bus service. |
| Service | `kintsugi_accounts/service.py` | `org.kintsugios.Accounts` on the session bus. Starts on demand and ends after two idle minutes. |
| Connection | `kintsugi_accounts/icloud.py` | Creates the account in EDS. EDS speaks CalDAV and CardDAV, finds calendars and address books and synchronizes them. |
| Clockenstein | `kintsugi_accounts/clockenstein.py` | Also adds the calendars to Clockenstein, the calendar of Mint 27 and its panel. It does not read EDS but has accounts of its own. |
| Mail | `kintsugi_accounts/mail.py` | Finds the iCloud addresses of the account, checks the mailbox and sets it up in the chosen mail program. |
| MailCraft | `kintsugi_accounts/mailcraft.py` | Uses MailCraft's own commands (`mailcraft-cli run`). The password is in the keyring. |
| Thunderbird | `kintsugi_accounts/thunderbird.py`, `thunderbird_password.py` | Writes the account to `prefs.js` of the default profile (backup: `prefs.js.before-kintsugi`) and the password to Thunderbird's password store. |
| Drive and photos | `kintsugi_accounts/files.py` | Sign-in at Apple and folders through [rclone](https://rclone.org/iclouddrive/) 1.76 or newer. Without rclone the page lacks this section. |
| Folders | `kintsugi_accounts/files_mount.py`, `data/kintsugi-icloud@.service` | Mounts one folder each and watches the session. |

Everything that uses EDS then sees the data by itself, for example GNOME Contacts. Mint has no contacts
program, so the package recommends it. At its first start it asks for the address book: choose "iCloud".

For Clockenstein the service uses that program's own Python code, as there is no interface to create
accounts. If Mint changes this code, it can break; the settings page then shows a notice. As the user
interface only knows the service, the connection can be replaced or extended later.

## Mail

- The sender is the address with `@icloud.com`, if there is one. `@me.com` and `@mac.com` can be chosen
  as further senders when writing.
- The mail program must be **closed** when mail is switched on or off, otherwise it would overwrite the
  change. This applies to signing out too.
- Switching off only removes an account that this page created, and deletes nothing in iCloud. What it
  was is in `~/.config/kintsugios-accounts/mail.json`.
- MailCraft: if there is unsent mail in the outbox, the account stays.
- Thunderbird: the local copies of the mails stay in the profile, as when removing an account in
  Thunderbird itself. With a primary password, Thunderbird asks for the password itself.
- Neither way is a guaranteed interface; an update can break them. `tests/run-mint27.sh` checks them with
  the real programs.

## iCloud Drive and photos

- `~/iCloud Drive` is writable. What you delete goes to the trash of iCloud. `iCloud Photos` in the
  pictures folder can only be viewed and copied.
- Apple does **not accept an app-specific password** here. The normal password and a two-factor code are
  needed. Neither is stored. Only the session remains, in rclone configurations encrypted with a key from
  the keyring. It too gives far-reaching access to iCloud.
- According to rclone the sign-in lasts 30 days. After that `files_mount.py` closes the folder and asks
  for a new one. On purpose, the session does not contain the Apple Account: otherwise rclone could send
  Apple a sign-in with an empty password at every access, and Apple locks accounts for that.
- The folders are mounted under `$XDG_RUNTIME_DIR/kintsugi-icloud`. What the user sees is a link to that
  place. It exists only while the folder is connected.
- The folders do not appear as drives on the desktop, in the panel or in Nemo, and can't be ejected
  there. They are switched on and off only on the iCloud page. If you unmount them in the terminal, they
  come back after a few seconds.
- Changes that are not uploaded yet prevent switching off and signing out.
- rclone calls this connection experimental. Apple can break it at any time.

## Password for calendars, contacts and mail

- Only an **app-specific password** (`abcd-efgh-ijkl-mnop`) from
  [account.apple.com](https://account.apple.com) works. The Apple Account needs two-factor authentication
  for it.
- The service rejects input that does not look like one before it sends anything. So the password of the
  Apple Account does not end up on the network by mistake.
- EDS and Clockenstein store it in the login keyring. MailCraft stores it there too, Thunderbird in its
  profile. Signing out deletes all entries. It can only be revoked at Apple.

## D-Bus interface

`org.kintsugios.Accounts`, `/org/kintsugios/Accounts`, `org.kintsugios.Accounts1`:

| Method | |
|---|---|
| `GetICloud() → a{sv}` | `signed-in`, `apple-id`, `calendars`, `contacts`, `calendar-names`, `address-book-names`, `clockenstein-missing`, `mail`, `mail-app`, `mail-address`, `mail-apps`, `files-available`, `files`, `files-expired`, `drive`, `photos` |
| `SignInICloud(s apple_id, s app_password)` | checks the password and creates the account |
| `SetICloudService(s service, b enabled)` | `calendars`, `contacts`, `drive` or `photos` |
| `SetICloudMailApp(s app)` | sets the mailbox up in `mailcraft` or `thunderbird`; empty removes it |
| `SignInICloudFiles(s apple_password) → (s next, a(ss) choices)` | sign-in for Drive and photos. `next` is `code`, `phone` (choice in `choices`) or empty when it is done |
| `ContinueICloudFiles(s answer) → (s next, a(ss) choices)` | the code, `sms` or the chosen number |
| `CancelICloudFiles()` | cancels the sign-in |
| `SignOutICloud()` | removes the account and password from this computer |

Signal `ICloudChanged`. Errors: `org.kintsugios.Accounts.Error.` with
`InvalidInput`, `WrongPassword`, `Unreachable`, `NotSignedIn`, `AlreadySignedIn`,
`NoMailbox`, `MailAppMissing`, `MailAppNotStarted`, `MailAppRunning`, `MailAlreadyThere`,
`UnsentMail`, `WrongCode`, `LoginExpired`, `FilesUnavailable`, `FolderInUse`, `UnsentFiles`, `Failed`.

## Test and build

```sh
tests/run.sh          # session bus, keyring and home of its own, a test server instead of iCloud
tests/run-mint27.sh   # the same in a container with Clockenstein and Thunderbird of Mint 27, and MailCraft
tests/run-files.sh    # iCloud Drive with the real rclone and an imitated Apple server
tools/build-deb.sh    # build/kintsugios-accounts_<version>_all.deb (without debhelper through Docker)
```

## Open

- **Mail**: sending through iCloud is not tested with a real account yet.
- One account per user.

## License

BSD-3-Clause
