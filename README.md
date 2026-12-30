# kintsugios-accounts

iCloud in KintsugiOS: der Dienst hinter der iCloud-Seite der Systemeinstellungen, der
Kalender, Kontakte, Postfach, iCloud Drive und Fotos eines Apple Accounts einbindet. Prototyp.

Apple und iCloud sind Marken der Apple Inc. KintsugiOS ist nicht mit Apple
verbunden. Dieses Repo enthält weder Code noch Grafiken von Apple.

## Aufbau

**Einstellungsseite → D-Bus-Dienst → Evolution Data Server (EDS) → iCloud**

| Teil | Datei | Aufgabe |
|---|---|---|
| Einstellungsseite | `settings/cs_icloud.py` | Oberfläche für Cinnamon (`cinnamon-settings icloud`). Die für Cutefish liegt in kintsugiOS/cutefish, `patches/settings/0102-icloud.patch`. Beide sprechen nur mit dem D-Bus-Dienst. |
| Dienst | `kintsugi_accounts/service.py` | `org.kintsugios.Accounts` auf dem Session-Bus. Startet bei Bedarf und beendet sich nach zwei Minuten Leerlauf. |
| Anbindung | `kintsugi_accounts/icloud.py` | Legt das Konto in EDS an. EDS spricht CalDAV und CardDAV, findet Kalender und Adressbücher und synchronisiert sie. |
| Clockenstein | `kintsugi_accounts/clockenstein.py` | Trägt die Kalender auch in Clockenstein ein, den Kalender von Mint 27 und seines Panels. Er liest EDS nicht, sondern hat eigene Konten. |
| Mail | `kintsugi_accounts/mail.py` | Findet die iCloud-Adressen des Kontos, prüft das Postfach und richtet es im gewählten Mail-Programm ein. |
| MailCraft | `kintsugi_accounts/mailcraft.py` | Nutzt MailCrafts eigene Befehle (`mailcraft-cli run`). Das Passwort liegt im Schlüsselbund. |
| Thunderbird | `kintsugi_accounts/thunderbird.py`, `thunderbird_password.py` | Schreibt das Konto in `prefs.js` des Standardprofils (Sicherung: `prefs.js.before-kintsugi`) und das Passwort in Thunderbirds Passwortspeicher. |
| Drive und Fotos | `kintsugi_accounts/files.py` | Anmeldung bei Apple und Ordner über [rclone](https://rclone.org/iclouddrive/) ab 1.76. Ohne rclone fehlt der Abschnitt auf der Seite. |
| Ordner | `kintsugi_accounts/files_mount.py`, `data/kintsugi-icloud@.service` | Hängt je einen Ordner ein und überwacht die Sitzung. |

Alles, was EDS nutzt, sieht die Daten danach von selbst, zum Beispiel GNOME
Kontakte. Mint bringt keine Kontakte-App mit, deshalb empfiehlt das Paket sie. Beim
ersten Start fragt sie nach dem Adressbuch: „iCloud“ wählen.
 Für Clockenstein nutzt der Dienst dessen eigenen Python-Code, weil es
keine Schnittstelle zum Anlegen von Konten gibt. Ändert Mint diesen Code, kann das
brechen. Die Einstellungsseite zeigt dann einen Hinweis. Weil die Oberfläche nur den Dienst
kennt, lässt sich die Anbindung später austauschen oder ergänzen.

## Mail

- Absender ist die Adresse mit `@icloud.com`, falls vorhanden. `@me.com` und
  `@mac.com` stehen beim Schreiben als weitere Absender zur Wahl.
- Das Mail-Programm muss beim Ein- und Ausschalten **beendet** sein, sonst würde es
  die Änderung überschreiben. Das gilt auch fürs Abmelden.
- Ausschalten entfernt nur ein Konto, das diese Seite angelegt hat, und löscht nichts
  in iCloud. Was es war, steht in `~/.config/kintsugios-accounts/mail.json`.
- MailCraft: Liegt noch Ungesendetes im Postausgang, bleibt das Konto stehen.
- Thunderbird: Die lokalen Kopien der Mails bleiben im Profil, wie beim Entfernen in
  Thunderbird selbst. Mit einem Hauptpasswort fragt Thunderbird selbst nach dem Passwort.
- Beide Wege sind keine zugesagten Schnittstellen und können mit einem Update brechen.
  `tests/run-mint27.sh` prüft sie mit den echten Programmen.

## iCloud Drive und Fotos

- `~/iCloud Drive` ist beschreibbar. Gelöschtes landet im Papierkorb von iCloud.
  `iCloud Photos` im Bilderordner lässt sich nur ansehen und kopieren.
- Apple nimmt hier **kein app-spezifisches Passwort**. Nötig sind das normale Passwort und
  ein Zwei-Faktor-Code. Beides wird nicht gespeichert. Es bleibt nur die Sitzung, in
  rclone-Konfigurationen, die mit einem Schlüssel aus dem Schlüsselbund verschlüsselt sind.
  Auch sie gibt weitreichenden Zugriff auf iCloud.
- Laut rclone gilt die Anmeldung 30 Tage. Danach schließt `files_mount.py` den Ordner und
  bittet um eine neue. In der Sitzung steht absichtlich auch kein Apple Account: rclone
  könnte sonst bei jedem Zugriff eine Anmeldung mit leerem Passwort an Apple schicken, und
  Apple sperrt Accounts dafür.
- Eingehängt sind die Ordner unter `$XDG_RUNTIME_DIR/kintsugi-icloud`. Was der Benutzer sieht,
  ist eine Verknüpfung dorthin. Sie besteht nur, solange der Ordner verbunden ist.
- Die Ordner erscheinen nicht als Laufwerk auf dem Schreibtisch, in der Leiste oder in
  Nemo und lassen sich dort nicht auswerfen. Aus- und eingeschaltet werden sie nur auf der
  iCloud-Seite. Wer sie im Terminal aushängt, bekommt sie nach wenigen Sekunden zurück.
- Noch nicht hochgeladene Änderungen verhindern das Ausschalten und Abmelden.
- rclone nennt diese Anbindung experimentell. Apple kann sie jederzeit brechen.

## Passwort für Kalender, Kontakte und Mail

- Es geht nur ein **app-spezifisches Passwort** (`abcd-efgh-ijkl-mnop`) von
  [account.apple.com](https://account.apple.com). Der Apple Account braucht dafür
  die Zwei-Faktor-Authentifizierung.
- Eingaben, die nicht so aussehen, lehnt der Dienst ab, bevor er etwas sendet.
  Das Passwort des Apple Accounts landet so nicht versehentlich im Netz.
- EDS und Clockenstein speichern es im Schlüsselbund der Anmeldung. MailCraft
  speichert es ebenfalls dort, Thunderbird in seinem Profil. Abmelden löscht alle Einträge.
  Widerrufen lässt es sich nur bei Apple.

## D-Bus-Schnittstelle

`org.kintsugios.Accounts`, `/org/kintsugios/Accounts`, `org.kintsugios.Accounts1`:

| Methode | |
|---|---|
| `GetICloud() → a{sv}` | `signed-in`, `apple-id`, `calendars`, `contacts`, `calendar-names`, `address-book-names`, `clockenstein-missing`, `mail`, `mail-app`, `mail-address`, `mail-apps`, `files-available`, `files`, `files-expired`, `drive`, `photos` |
| `SignInICloud(s apple_id, s app_password)` | prüft das Passwort und legt das Konto an |
| `SetICloudService(s service, b enabled)` | `calendars`, `contacts`, `drive` oder `photos` |
| `SetICloudMailApp(s app)` | richtet das Postfach in `mailcraft` oder `thunderbird` ein, leer entfernt es |
| `SignInICloudFiles(s apple_password) → (s next, a(ss) choices)` | Anmeldung für Drive und Fotos. `next` ist `code`, `phone` (Auswahl in `choices`) oder leer, wenn sie fertig ist |
| `ContinueICloudFiles(s answer) → (s next, a(ss) choices)` | der Code, `sms` oder die gewählte Nummer |
| `CancelICloudFiles()` | bricht die Anmeldung ab |
| `SignOutICloud()` | entfernt Konto und Passwort von diesem Computer |

Signal `ICloudChanged`. Fehler: `org.kintsugios.Accounts.Error.` mit
`InvalidInput`, `WrongPassword`, `Unreachable`, `NotSignedIn`, `AlreadySignedIn`,
`NoMailbox`, `MailAppMissing`, `MailAppNotStarted`, `MailAppRunning`, `MailAlreadyThere`,
`UnsentMail`, `WrongCode`, `LoginExpired`, `FilesUnavailable`, `FolderInUse`, `UnsentFiles`, `Failed`.

## Testen und bauen

```sh
tests/run.sh          # eigener Session-Bus, Schlüsselbund und Home, eigener Testserver statt iCloud
tests/run-mint27.sh   # dasselbe in einem Container mit Clockenstein und Thunderbird von Mint 27 und MailCraft
tests/run-files.sh    # iCloud Drive mit dem echten rclone und einem nachgebauten Apple-Server
tools/build-deb.sh    # build/kintsugios-accounts_<version>_all.deb (ohne debhelper per Docker)
```

## Offen

- **Mail**: Das Senden über iCloud ist noch nicht mit einem echten Konto getestet.
- Ein Konto pro Benutzer.
- Noch nicht im ISO: Der iso-builder muss das Paket bauen und installieren.
- Lizenz noch nicht festgelegt, deshalb fehlt `debian/copyright`.
