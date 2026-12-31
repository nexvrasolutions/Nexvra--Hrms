# Signed-in devices and "Remember this device"

Code: `backend/apps/accounts/devices.py`, `backend/apps/core/middleware.py`, `frontend/src/components/employees/DevicesCard.tsx`, `frontend/src/components/layout/ReauthDialog.tsx`.

## What was there before

The session cookie (`nexvra_session`) lasts 30 days **without use** (`SESSION_COOKIE_AGE`). Every real use starts the 30 days again, and the cookie survives closing the browser. Someone who opens the app at least once a month is therefore not asked for the password. The password was needed again after 30 unused days, after a password change, or when the browser's cookies were cleared.

What was missing: a longer choice for trusted devices, a list of signed-in devices, a way to end one device, and a password check before sensitive changes.

## How it works now

| | Without the tick | "Remember this device" ticked |
|---|---|---|
| Signed in without use for | 30 days (`SESSION_COOKIE_AGE`) | 90 days (`REMEMBER_DEVICE_IDLE_DAYS`) |
| Password needed again at the latest | no fixed end while it is used | 365 days after the password sign-in (`REMEMBER_DEVICE_DAYS`) |

- A remembered device holds a second cookie, `nexvra_device`: a random 256-bit credential. It is `HttpOnly` (JavaScript cannot read it), `Secure` in production and `SameSite=Lax`. The server stores only its SHA-256 hash.
- It is accepted at one address only, `GET /api/auth/session/`, where it opens a normal new session. It never authorises any other request.
- It is replaced at every use and about once a day while signed in. If an already replaced credential is shown again, the cookie was copied: that device is signed out, a HIGH security event is recorded and the person is notified. Two tabs opening together (within 60 seconds) are not treated as a copy.
- Every request checks that its device was not signed out, so ending a device works at once.

## What ends a device

| Event | Effect |
|---|---|
| Sign out | This device, including the remembered credential |
| Sign out one device / all other devices (My profile) | Those devices |
| Super Admin: Users & roles → device icon | That device of that person |
| Password changed by the person | All other devices |
| Password reset by link or set by an administrator | All devices |
| Account disabled | All devices; enabling the account again does not bring them back |
| Employee set to Exited | All devices, and the account is disabled. This is the default (Settings, "Disable sign-in when an employee exits"). If an administrator switches that off, the person is signed out but can sign in again with the password |

Clearing the browser's cookies, or private browsing, also ends the remembered state.

## Password again before sensitive changes

These need the password to have been typed on this device in the last 15 minutes (`REAUTH_SECONDS`): creating or changing user accounts, creating, changing or deleting roles, and for employee records: role, email, account status, exit, and creating somebody with a role above Employee. Opening a remembered device does not count as typing the password. Payroll was left as it is.

## The 10-year preference

It is supported (`REMEMBER_DEVICE_DAYS=3650`, the maximum) but **not switched on**. `manage.py check --deploy` warns (`nexvra.W005`) above 400 days.

- **No browser keeps a cookie for 10 years.** Chrome and others shorten it to 400 days. The app sends the cookie again while the device is used, so 10 years works only for a device that is used regularly (at least every `REMEMBER_DEVICE_IDLE_DAYS`).
- **A lost, stolen, sold or shared device stays signed in** until somebody signs it out. With one year, a forgotten device ends by itself.
- **Malware or a person with access to the unlocked browser profile** can use the account for the whole period. Rotation discovers a copied cookie only when both copies are used.
- **Payroll, salaries and personal documents** are behind this sign-in, so the damage of one lost device is high for HR and Super Admin.
- **Little gain:** with one year, a trusted device asks for the password once a year.

Recommendation: keep 365 days and 90 unused days. If 10 years is still wanted, keep the 90-day limit, require a screen lock on every device, and sign out devices of leavers and lost devices immediately.

## Settings (environment)

| Variable | Default | Meaning |
|---|---|---|
| `REMEMBER_DEVICE_DAYS` | `365` | 0 = off: the tick box is not shown and remembered devices must sign in again; maximum 3650 |
| `REMEMBER_DEVICE_IDLE_DAYS` | `90` | Never shorter than `SESSION_COOKIE_AGE` |
| `REAUTH_SECONDS` | `900` | How long a typed password counts for sensitive changes |

A shorter `REMEMBER_DEVICE_DAYS` also applies to devices that are already remembered; a longer one applies to new sign-ins.

## Known limits

- Browser push notifications are registered separately. A device signed out from elsewhere can still show push notifications until the person turns them off or the browser drops them.
- Sessions opened before this feature continue, and appear in the list after their next use.
