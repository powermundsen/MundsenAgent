# Fra fersk klone til egen assistent

Kan du ikke kode? Gi heller [BYGG.md](../BYGG.md) til Claude Code eller Codex.

Dette er den korte veien. Du får en assistent i Telegram som kjører på din egen
maskin, husker det du forteller den og bruker abonnementet du allerede har.
Den starter helt tom. Alt den vet om deg, kommer fra deg.

> **Les dette først.** Det finnes ingen ferdig utgivelse ennå. Installasjonen er
> testet med simulerte leverandører, men ikke fra start til slutt med ekte
> innlogging på en ren maskin. Bruk en egen lokal bruker eller en virtuell
> maskin, ikke en konto med viktige filer.

## Dette trenger du

- macOS eller Linux med minst 1,5 GiB ledig plass
- et Claude- eller ChatGPT-abonnement, gjerne begge
- Telegram på telefonen

Du trenger ingen API-nøkkel, og ingenting faktureres per melding.

## 1. Hent koden og start installasjonen

```sh
git clone https://github.com/powermundsen/MundsenAgent.git "$HOME/MundsenAgent-source"
bash "$HOME/MundsenAgent-source/installer/install.sh" "$HOME/MundsenAgent"
```

Den første mappen er kildekode. Den andre er din private assistent. Hold dem
adskilt, og legg aldri den private mappen i et offentlig repo.

## 2. Svar på spørsmålene

| Spørsmål | Råd |
|---|---|
| Navn, språk, tidssone og tone | Velg det du vil. Tidssonen styrer påminnelsene |
| Søk i eldre notater | Nyttig etter noen uker. Inntil tre korte utdrag følger da med meldingen til Claude eller OpenAI |
| Bilder og dokumenter | Slå på hvis assistenten skal kunne lese det du sender |
| Rolig tid | Standard er 22 til 08. Påminnelser venter til den er over |
| Oppfølging | Hvor mange ganger du vil bli minnet på nytt til du sier at noe er gjort. 0 er av |
| Telegram-bot | Lag en ny hos `@BotFather`, og lim inn tokenet når du blir spurt. Det vises ikke |
| Innlogging | Logg inn med ditt eget abonnement i nettleseren |

Trykk Enter for å beholde standardvalget. Alt valgfritt er da av.

## 3. Bli kjent

Assistenten åpner med en samtale, ikke et skjema. Den spør hva du heter, hvordan
du vil ha svar, hva du trenger hjelp til og hva den skal holde seg unna. Skriv
`/skip` for å hoppe over. Svarene lagres som vanlige tekstfiler i
`instance/`, og du kan lese, rette og slette dem når du vil.

## 4. Sjekk at alt virker

```sh
"$HOME/MundsenAgent/bin/mundsen-agent" health --network
```

Prøv deretter dette i Telegram:

1. «Husk at jeg liker korte svar.»
2. «Minn meg på å vanne plantene i morgen.»
3. `/new`, og så «Hva vet du om meg?»

Svaret på den siste skal bygge på det du nettopp sa.

## Hva den kan

| Evne | Status | Slik får du den |
|---|---|---|
| Samtale i Telegram, bytte mellom Claude og Codex | På | `/claude`, `/codex`, `/auto` |
| Huske profil, åpne tråder og dagens notater | På | Fortell den det |
| Påminnelser på dato | På | «Minn meg på …». De har dato, ikke klokkeslett |
| `/done` og `/snooze` på påminnelser | På | `/snooze 3` venter tre dager |
| Rolig tid | På, 22 til 08 | `MUNDSEN_QUIET_HOURS` |
| Oppfølging til noe er gjort | Av | `MUNDSEN_REMINDER_FOLLOWUPS=2` |
| Søk i eldre notater | Av | `features enable memory-search` |
| Bilder og dokumenter | Av | `features enable attachments` |
| Fremdrift under lange svar | Av | `features enable live-progress` |
| Egne oppskrifter for faste oppgaver | Klar | Legg en skill i `instance/skills/<navn>/SKILL.md` og start tjenesten på nytt. En skill som feiler sikkerhetsskannet eller har samme navn som en medfølgende, slås ikke på |
| Analyse av trening fra Apple Health | Av | [local-health](local-health.md) |
| Talemeldinger | Krever eget program | [features](features.md) |
| Morgenbrief, ukesoppsummering og andre faste jobber | Valgfritt | Linjer i `instance/schedule.md`, eller be assistenten legge dem inn |
| Lange oppgaver i bakgrunnen | På | `/bakgrunn <oppgave>`, `/jobber` |
| Slå på et utkast til skill | På | `/skill <navn>` |
| Grok, lokal modell | Av | [BYGG.md](../BYGG.md), steg 5 |
| Kalender og e-post (kun lesing) | Av | `mundsen-agent connect calendar` eller `email` |
| Sikkerhetskopi og systemsjekk | På | `/backup`, `/sjekk` |
| Smarthus og overvåking | Krever eget program | [connectors](connectors.md). Bare tilkoblingspunktet er med |
| Nettsøk, kjøp, sende e-post og meldinger til andre | Ikke bygget | |

Kommandoen for å slå på noe er for eksempel:

```sh
"$HOME/MundsenAgent/bin/mundsen-agent" features
"$HOME/MundsenAgent/bin/mundsen-agent" features enable memory-search
"$HOME/MundsenAgent/bin/mundsen-agent" service restart
```

Innstillinger med store bokstaver endres i `config/runtime.env`.

## Oppsett for daglig bruk i Telegram

Når grunnoppsettet svarer i Telegram, åpner du `config/runtime.env` i din
egen installasjon. Oppdater disse verdiene. Har du allerede slått på andre
funksjoner, behold dem i den samme kommaseparerte listen.

```dotenv
MUNDSEN_FEATURES=live-progress,extended-commands,circuit-breaker
MUNDSEN_QUIET_HOURS=23-07
MUNDSEN_REMINDER_FOLLOWUPS=2
```

Dette gir fremdriftsmelding ved lange svar, modellvalg med `/models`, pause
for en agent som feiler gjentatte ganger i automodus, og oppfølging av åpne
påminnelser. Bruk `/done` når en påminnelse er ferdig. Rolig tid følger
tidssonen du valgte under oppsettet.

Legg til `memory-search` hvis du vil hente inn eldre notater i samtalen.
Relevante utdrag følger da med til agenten som svarer. Legg til `attachments`
hvis du også vil sende bilder og dokumenter til agenten.

Kjør disse kommandoene som brukeren som installerte Mundsen Agent:

```sh
"$HOME/MundsenAgent/bin/mundsen-agent" service restart
"$HOME/MundsenAgent/bin/mundsen-agent" health
```

Prøv `/models` i Telegram og opprett en påminnelse med en oppdiktet oppgave.
Tilbakeføring gjøres ved å gjenopprette de forrige verdiene og starte
tjenesten på nytt.

Bruk din egen Telegram-bot og dine egne abonnementer. Bygg opp profil og
minne i din egen samtale. Ved deling av oppsettet holder det å dele denne
oppskriften. Hold `config/secrets.env`, `instance/`, logger og vedlegg i
din private installasjon. For egne kalendere, smarthus og varsler bruker du
[tilkoblingspunktet for lokale programmer](connectors.md) med egne tilganger.

## Hva som er privat

Notatene blir liggende på maskinen din. Meldingene dine går gjennom Telegram,
og meldingen pluss relevante notater sendes til Claude eller OpenAI når
assistenten svarer. Prosjektet har ingen server og får ingen kopi.

Claude når bare notatmappen og vedlegg du sender. Codex har en videre lesetilgang.
Les [verktøygrensen](../SECURITY.md#verktøygrense-per-agent) før du velger, og
[personvern](../PRIVACY.md) for hele dataflyten.

## Når noe ikke virker

| Problem | Prøv |
|---|---|
| Ingen svar | `mundsen-agent health`, så `mundsen-agent service restart` |
| «Agenten må logges inn på nytt» | `mundsen-agent auth all` |
| Den har glemt noe | `mundsen-agent memory search <ord>` viser hva som er lagret |
| `health` klager på et notat | Filen kan leses av andre. Kjør `chmod 600` på den |
| En påminnelse kom ikke | `mundsen-agent health` viser linjer den ikke forstår |

`mundsen-agent` ligger i `bin/` i den private mappen.
