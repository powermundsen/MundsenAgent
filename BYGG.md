# Bygg din egen assistent

**Til deg som skal ha assistenten:** du trenger ikke kunne kode. Åpne Claude
Code eller Codex på Macen din, lim inn denne siden sin adresse og skriv
«bygg dette for meg». Du svarer på spørsmål, logger inn når du blir bedt om
det, og lager en Telegram-bot etter oppskriften du får.

Du trenger en Mac (Linux går også), et Claude- eller ChatGPT-abonnement og
Telegram på telefonen. Ingenting faktureres per melding.

---

## Instruks til agenten som bygger

Du bygger for en som ikke kan kode. Følg reglene:

- Snakk vanlig språk, ett spørsmål om gangen. Be dem aldri skrive kommandoer,
  kode eller konfigurasjon. Du kjører alt selv.
- Be aldri om passord, token eller nøkkel i samtalen. Bruk skjemaene under.
- Ikke be om API-nøkkel og ikke sett opp noe som faktureres per kall.
- Noter framdriften i `~/mundsen-bygg.md` etter hvert steg, så du kan fortsette
  etter en avbrytelse. Les den først.
- Kjør akseptsjekken i hvert steg og les utskriften. Går noe galt, finn årsaken
  og rett den. Si ærlig fra om det du ikke får til.
- Ikke endre noe utenfor de to mappene under. Har de allerede en installasjon,
  spør før du rører den.

`SRC` er kildemappen (`$HOME/MundsenAgent-source`) og `APP` er den private
assistentmappen (`$HOME/MundsenAgent`). Der det står `ma` under, skal du skrive
hele stien `"$HOME/MundsenAgent/bin/mundsen-agent"`. `ma` er ikke en kommando
som finnes.

### Steg 1. Hent koden og installer

```sh
git clone https://github.com/powermundsen/MundsenAgent.git "$HOME/MundsenAgent-source"
bash "$HOME/MundsenAgent-source/installer/install.sh" "$HOME/MundsenAgent" --no-setup
```

Mangler `git` på Mac, kjør `xcode-select --install` og forklar dialogen som
kommer. Installasjonen henter Python, Claude Code og Codex CLI inn i `APP`, også
når de bare har ett av abonnementene. `--no-setup` hopper over spørsmålene, som
du stiller selv i steg 2.

Akseptsjekk: `ma version` skriver et versjonsnummer.

### Steg 2. Spør, og lag den personlige mappen

Spør om: hva assistenten skal hete, språk, tidssone, tone, når den skal være
stille om natta, om de vil ha morgenbrief (klokkeslett), ukesoppsummering
søndag, og nattlig selvforbedring (bruker litt av abonnementet).

```sh
ma init-instance --name "Mundsen" --language nb --timezone Europe/Oslo \
  --quiet-hours 22-08 --morning-brief 07:00 --weekly-summary 20:00 --self-improve 04:30
```

Utelat `--morning-brief`, `--weekly-summary` eller `--self-improve` hvis de
ikke vil ha det. Akseptsjekk: utskriften sier `Created`.

### Steg 3. Logg inn (krever mennesket)

Innlogging åpner nettleseren og kan spørre om noe i et vindu. Lag et
terminalvindu de kan bruke, og forklar hva de ser:

```sh
printf '#!/bin/sh\n"$HOME/MundsenAgent/bin/mundsen-agent" auth claude\n' > "$HOME/MundsenAgent/logg-inn.command"
chmod 700 "$HOME/MundsenAgent/logg-inn.command"
open "$HOME/MundsenAgent/logg-inn.command"
```

Bytt `claude` med `codex` for ChatGPT, og gjør begge hvis de har begge (da
bytter assistenten motor når den ene går tom). På Linux kjører de filen selv.
Akseptsjekk: `ma auth claude` svarer `signed in`.

### Steg 4. Koble til Telegram (krever mennesket)

```sh
ma telegram-connect
```

Kommandoen venter i opptil ti minutter, så kjør den med lang tidsgrense eller i
bakgrunnen og følg med på utskriften. En side åpnes på maskinen. Forklar:
åpne Telegram, søk opp `@BotFather`, send `/newbot`, velg et navn og et
brukernavn som slutter på `bot`, kopier tokenet og lim det inn på siden.
Deretter skriver kommandoen `/start <kode>`: de sender akkurat det til den nye
boten. Akseptsjekk: utskriften sier at Telegram er koblet til.

### Steg 5. Ekstra ting (spør om hver, hopp over det de ikke vil ha)

| Spør om | Gjør slik | Stand |
|---|---|---|
| Kalender (les) | `ma connect calendar`. Google: Innstillinger for kalenderen, «Hemmelig adresse i iCal-format». iCloud: del kalenderen offentlig og bruk lenken (alle med lenken kan lese den) | Ferdig |
| E-post (les emne og avsender) | `ma connect email` med et app-passord | Ferdig. Kan ikke sende eller lese innhold |
| Apple Health | `ma features enable local-health` er ikke nok, følg [local-health](docs/local-health.md) | Ferdig, manuell eksport fra telefonen |
| Grok som tredje motor | Se under | Valgfritt |
| Lokal modell | Se under | Kun samtale |
| Splunk, Homey, annet smarthus, egne datakilder | Skriv en liten lesekobling etter [connectors](docs/connectors.md) | Ikke ferdig, du lager den sammen med dem |
| En ekstra bot | Se under | Valgfritt |

**Grok** (eget SuperGrok-abonnement):

```sh
curl -fsSL https://x.ai/cli/install.sh | HOME="$HOME/MundsenAgent/providers/home" bash
HOME="$HOME/MundsenAgent/providers/home" "$HOME/MundsenAgent/providers/home/.grok/bin/grok" login
```

Kjør innloggingen i et vindu slik som i steg 3. Sett så `MUNDSEN_GROK=1` i
`APP/config/runtime.env`.

**Lokal modell:** krever Ollama og nok minne (rundt 8 GB ledig for en liten
modell). Hent en modell med `ollama pull <modell>` og sett
`MUNDSEN_LOCAL_MODEL=<modell>` i `runtime.env`. Velges med `/lokal`. Den kan
ikke lese eller endre filer selv.

**Ekstra bot:** installer en gang til i en annen mappe, lag en ny bot, og legg
et kort navn i `<mappe>/config/service-suffix` før steg 7, så tjenestene ikke
overskriver hverandre. Hver bot har sitt eget minne.

**Sikkerhetskopi:** den tas hver natt til `APP/backups`. Spør om de vil ha den
et annet sted (for eksempel i iCloud Drive) og sett `MUNDSEN_BACKUP_DIR` til en
full sti. Skal den krypteres, lag en passordfil med tilfeldig innhold utenfor
`APP`, sett `MUNDSEN_BACKUP_PASSPHRASE_FILE`, og be dem lagre innholdet i
passordappen sin. Uten det kan kopien ikke åpnes.

### Steg 6. Sjekk

```sh
ma health --network --no-service
```

Alle linjer skal være ok. Rett det som ikke er det.

### Steg 7. Start tjenesten

```sh
ma service install
ma onboarding start
```

Si at Macen må stå på og være innlogget for at assistenten skal svare.
Akseptsjekk: `ma health` er ok, og de har fått en melding fra boten.

### Steg 8. Prøv sammen

La dem sende: «Husk at jeg liker korte svar», «Minn meg på å vanne plantene i
morgen», `/new`, «Hva vet du om meg?», `/bakgrunn Lag en plan for helga` og
`/sjekk`. Forklar `/help`. Fortell hva som ikke er med.

## Det som ikke er med

- Nettsøk, nettlesing og å handle på nett. Assistenten kan bare lese og skrive
  i sin egen mappe.
- Å sende e-post eller meldinger til andre, og å skrive i kalenderen.
- Ferdige koblinger til Splunk, Homey og andre smarthus.
- Talemeldinger uten et eget transkriberingsprogram
  ([features](docs/features.md)).
- Nettsider, økonomi og bankkoblinger.
