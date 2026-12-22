# Surfvakt Skåne

Programmet hämtar prognoser från fem vädertjänster var tredje timme, lägger samman dem, bedömer tio surfställen och mejlar dig när något av dem ser ut att fungera i dagsljus inom två dygn. Det bygger också en karta med läget timme för timme.

Du får ett mejl per nytt tillfälle. Samma tillfälle mejlas igen bara om prognosen går från "surfbart" till "bra".

## Kom igång på GitHub (gratis)

**1. Skapa ett repository** på https://github.com/new. Kalla det `surfvakt` och välj **Public** (gratiskonton behöver det för att kartan ska få en webbadress).

**2. Ladda upp filerna.** Packa upp zip-filen, välj *Add file → Upload files* och dra in allt som ligger i mappen `surfvakt`. Mappen `.github` är ofta dold på datorn. Skapa därför den filen för hand:
- *Add file → Create new file*
- skriv namnet `.github/workflows/surfvakt.yml`
- klistra in innehållet från `workflow-kopia.txt` och spara

**3. Slå på kartan** under *Settings → Pages*: välj **GitHub Actions** som *Source*.

**4. Kontrollera att GitHub mejlar dig** på https://github.com/settings/notifications. Under *Participating, @mentions and custom* ska **Email** vara valt, och överst väljer du vilken adress mejlen går till.

**5. Testa.** Gå till *Actions → Surfvakt → Run workflow* och kryssa i "Skicka bara ett testlarm". Ett ärende dyker upp under *Issues* och ett mejl kommer från GitHub (titta även i skräpposten). Kör sedan en gång utan krysset. Efter någon minut finns kartan på `https://DITT-NAMN.github.io/surfvakt/`.

Sedan sköter det sig självt. Om en körning misslyckas brukar GitHub mejla dig om det.

## Så fungerar larmen

Varje larm blir ett ärende (*issue*) som nämner projektets ägare, och därför mejlar GitHub det till dig. Inget mejllösenord behövs. Larmen är synliga för alla eftersom projektet är publikt, men din mejladress syns inte. Gamla ärenden kan du stänga när du vill, det påverkar inget.

**Vill du hellre skicka via ett eget mejlkonto?** Ta bort raden `LARM: github` i `.github/workflows/surfvakt.yml` och lägg i stället in:

```
      MAIL_TILL: ${{ secrets.MAIL_TILL }}
      SMTP_USER: ${{ secrets.SMTP_USER }}
      SMTP_PASSWORD: ${{ secrets.SMTP_PASSWORD }}
```

Skapa sedan hemligheterna med de namnen under *Settings → Secrets and variables → Actions*. För Gmail måste `SMTP_PASSWORD` vara ett applösenord. Andra leverantörer behöver även `SMTP_HOST` och `SMTP_PORT`.

## Vädertjänsterna

| Källa | Vind | Vågor | Hämtas från |
|---|---|---|---|
| SMHI | ja | nej | SMHI:s öppna data (SNOW1g) |
| YR / MET Norway | ja | där deras havsmodell täcker | api.met.no |
| DMI | ja | ja | DMI:s öppna data (HARMONIE och WAM) |
| ECMWF | ja | ja | Open-Meteo |
| DWD | ja | ja | Open-Meteo |

- Timme för timme används **medianen** av källorna, så en prognos som sticker ut får inte styra. För riktningar används medelriktningen.
- Kartan visar vad varje källa säger, och mejlet hur många av dem som når gränserna.
- Om en tjänst inte svarar räknar programmet vidare på de andra. Under *Actions* ser du i loggen vilka som svarade.
- Historiken som behövs för att räkna blåsttimmar kommer från ECMWF och DWD. Svarar inte Open-Meteo räknas timmarna från nu, och Mölle kan då missas.
- Ingen av tjänsterna kräver konto eller nyckel. YR kräver att programmet uppger vem som frågar, och på GitHub skickas projektets adress automatiskt. **Läs och godkänn [YR:s villkor](https://docs.api.met.no/doc/TermsOfService) innan du startar.** De ska godkännas av en människa.

## Ändra gränserna

Allt finns i `spots.json`. Öppna filen på GitHub, tryck på pennan, ändra och spara. Nästa körning använder de nya värdena.

| Fält | Betydelse |
|---|---|
| `vind` | varifrån vinden ska komma, i grader medurs (0 nord, 90 ost, 180 syd, 270 väst) |
| `min_vind`, `min_timmar` | minsta vindstyrka i m/s och hur många timmar i rad |
| `min_vag`, `bra_vag` | våghöjd i meter för "surfbart" och "bra" |
| `efter_timmar` | hur länge efter blåsten vågorna får räknas |
| `bara_dagsljus` | `false` om du även vill ha larm för mörka timmar |

Syd- och nordvästkusten larmar från 1,0 m ("bra" från 1,3 m). Ostkusten larmar från 0,6 m ("bra" från 0,9 m), utom Gislövshammar som har 0,7 och 1,0 m. Får du för få mejl sänker du `min_vag`. Kopiera ett block för att lägga till ett ställe: `lat` och `lon` är platsen på kartan, `hav` är en punkt en bit ut till havs där prognosen hämtas.

## Varifrån gränserna kommer

| Ställe | Underlag |
|---|---|
| Kåseberga | Ditt eget mått. Stöds av [Surfzone](https://www.surfzone.se/forums/topic/sallskap-vagsurf-i-sodra-sverige/) (SV minst 10 m/s i några timmar) och [Surf-Forecast](https://www.surf-forecast.com/breaks/Kaseberga) (vågor från SSV) |
| Vik | [SurfCams](https://surf-cams.com/spot/vik-osterlen): O–SO i flera timmar, bäst med vågor på 0,9–1,8 m |
| Knäbäckshusen | Samma som Vik. [0645am](https://www.0645am.com/2010/07/15/knabackshusen-pa-svag-sydostlig/) beskriver 9 m/s SO som i svagaste laget |
| Vitemölla, Gislövshammar | [Adventure Finder](https://www.adventurefinder.se/aventyr/kitesurfing/) och [Surfzone](https://www.surfzone.se/forums/topic/surf-i-skane-3/). Riktningarna är belagda, styrka och timmar är uppskattade |
| Kämpinge | [FindWind](https://www.findwind.se/spot/k%C3%A4mpinge) och [Surfzone](https://www.surfzone.se/forums/topic/blivande-vagsurfare/) (bäst på SO). Styrka och timmar är uppskattade |
| Löderup | [Atlas](https://atlas.se/guider/surfa-i-sverige-2026) (friskt från söder). Styrka och timmar är uppskattade |
| Mölle | [SurfCams](https://surf-cams.com/spot/molle) och [Freeride](https://www.freeride.se/julsurfing-i-skanska-molle/): ungefär ett dygn med hård NV. Programmet nöjer sig med 12 timmar och låter våghöjden avgöra resten |
| Skäret | Källorna går isär om riktningen. V–NNV är ditt val. [Surfsverige](http://surfsverige.se/index.php/forum/2-surfforum/20528-skaeret-vs-moelle) anger stadigt runt 14 m/s |
| Klitterhus | [Adventure Finder](https://www.adventurefinder.se/aventyr/kitesurfing/) (NV). Styrka och timmar är uppskattade |

Kraven på vågperiod är satta lägre än i guiderna, eftersom prognosen anger medelperiod.

## Bra att veta

- [Open-Meteo](https://open-meteo.com/) är gratis för icke-kommersiellt bruk.
- Våghöjden gäller öppet vatten. Inne vid stranden kan den vara lägre.
- GitHub kan starta schemalagda körningar en stund för sent.
- Du får inget mejl om ett tidigare larm försämras. Kolla kartan innan du åker.

## Köra på egen dator

Python 3.9 eller senare räcker, inga paket behövs (på Windows även `pip install tzdata`).

För att få med YR sätter du miljövariabeln `KONTAKT` till din mejladress eller webbplats.

```
python surfvakt.py --demo      # kartan med påhittat väder, öppna site/index.html
python surfvakt.py --torrkor   # riktig prognos, skriver ut mejlet i stället för att skicka
python -m unittest discover test
```
