# AutoPurge Discord

Starter projektu: bot Discord + panel WWW. Pozwala konfigurować wiele kanałów, interwał (minimum 120 sekund), role do czyszczenia, zachowywanie przypiętych wiadomości i pauzowanie reguł.

## Start
1. Utwórz aplikację/bota: https://discord.com/developers/applications
2. Nadaj botowi: View Channel, Read Message History, Manage Messages.
3. W OAuth2 dodaj redirect URL `http://localhost:8000/auth/callback`.
4. Skopiuj `.env.example` do `.env` i wpisz token oraz dane OAuth aplikacji.
5. Uruchom `docker compose up --build`, potem otwórz http://localhost:8000.
6. Zaloguj się Discordem. Zarządzać mogą osoby z Manage Server lub Administrator.

## Hosting
Wdróż jako kontener Docker na hostingu 24/7 z trwałym wolumenem `/data`.
Ustaw PUBLIC_BASE_URL na publiczny adres HTTPS i dodaj ten sam adres z `/auth/callback`
w OAuth2 Discord Developer Portal. Nigdy nie publikuj pliku `.env`.

Wiadomości młodsze niż 14 dni są kasowane partiami; starsze pojedynczo (wolniej i z limitami API).
Czyszczenie jest trwałe — testuj najpierw na prywatnym kanale.
