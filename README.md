# kintsugi-accounts

iCloud in KintsugiOS: eine Seite in den Systemeinstellungen von Cinnamon, die
Kalender und Kontakte eines Apple Accounts einbindet. Prototyp.

Apple und iCloud sind Marken der Apple Inc. KintsugiOS ist nicht mit Apple
verbunden. Dieses Repo enthält weder Code noch Grafiken von Apple.

## Aufbau

**Einstellungsseite → D-Bus-Dienst → Evolution Data Server (EDS) → iCloud**

| Teil | Datei | Aufgabe |
|---|---|---|
| Einstellungsseite | `settings/cs_icloud.py` | Oberfläche (`cinnamon-settings icloud`). Spricht nur mit dem D-Bus-Dienst. |
| Dienst | `kintsugi_accounts/service.py` | `org.kintsugios.Accounts` auf dem Session-Bus. Startet bei Bedarf und beendet sich nach zwei Minuten Leerlauf. |
| Anbindung | `kintsugi_accounts/icloud.py` | Legt das Konto in EDS an. EDS spricht CalDAV und CardDAV, findet Kalender und Adressbücher und synchronisiert sie. |
| Clockenstein | `kintsugi_accounts/clockenstein.py` | Trägt die Kalender auch in Clockenstein ein, den Kalender von Mint 27 und seines Panels. Er liest EDS nicht, sondern hat eigene Konten. |

Alles, was EDS nutzt, sieht die Daten danach von selbst, zum Beispiel GNOME
Kontakte. Mint bringt keine Kontakte-App mit, deshalb empfiehlt das Paket sie. Beim
ersten Start fragt sie nach dem Adressbuch: „iCloud“ wählen.
 Für Clockenstein nutzt der Dienst dessen eigenen Python-Code, weil es
keine Schnittstelle zum Anlegen von Konten gibt. Ändert Mint diesen Code, kann das
brechen. Die Einstellungsseite zeigt dann einen Hinweis. Weil die Oberfläche nur den Dienst
kennt, lässt sich die Anbindung später austauschen oder ergänzen.

## Passwort

- Es geht nur ein **app-spezifisches Passwort** (`abcd-efgh-ijkl-mnop`) von
  [account.apple.com](https://account.apple.com). Der Apple Account braucht dafür
  die Zwei-Faktor-Authentifizierung.
- Eingaben, die nicht so aussehen, lehnt der Dienst ab, bevor er etwas sendet.
  Das Passwort des Apple Accounts landet so nicht versehentlich im Netz.
- EDS und Clockenstein speichern es im Schlüsselbund der Anmeldung. Abmelden löscht
  beide Einträge.
  Widerrufen lässt es sich nur bei Apple.

## D-Bus-Schnittstelle

`org.kintsugios.Accounts`, `/org/kintsugios/Accounts`, `org.kintsugios.Accounts1`:

| Methode | |
|---|---|
| `GetICloud() → a{sv}` | `signed-in`, `apple-id`, `calendars`, `contacts`, `calendar-names`, `address-book-names`, `clockenstein-missing` |
| `SignInICloud(s apple_id, s app_password)` | prüft das Passwort und legt das Konto an |
| `SetICloudService(s service, b enabled)` | `calendars` oder `contacts` |
| `SignOutICloud()` | entfernt Konto und Passwort von diesem Computer |

Signal `ICloudChanged`. Fehler: `org.kintsugios.Accounts.Error.` mit
`InvalidInput`, `WrongPassword`, `Unreachable`, `NotSignedIn`, `AlreadySignedIn`, `Failed`.

## Testen und bauen

```sh
tests/run.sh          # eigener Session-Bus, Schlüsselbund und Home, eigener Testserver statt iCloud
tests/run-mint27.sh   # dasselbe in einem Container mit dem Clockenstein von Mint 27
tools/build-deb.sh    # build/kintsugi-accounts_<version>_all.deb (ohne debhelper per Docker)
```

## Offen

- **Mail** richtet die Seite nicht selbst ein, sie öffnet nur das Mail-Programm.
- **iCloud Drive** und **Fotos** fehlen.
- Ein Konto pro Benutzer.
- Noch nicht im ISO: Der iso-builder muss das Paket bauen und installieren.
- Lizenz noch nicht festgelegt, deshalb fehlt `debian/copyright`.
