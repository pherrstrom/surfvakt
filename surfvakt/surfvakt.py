#!/usr/bin/env python3
"""Surfvakt Skåne: lägger samman prognoser från SMHI, YR, DMI, ECMWF och DWD, bedömer varje spot, mejlar och ritar kartan.

  python surfvakt.py              hämta prognos, mejla nya surffönster, bygg kartan
  python surfvakt.py --torrkor    samma sak, men skriv ut mejlet i stället för att skicka det
  python surfvakt.py --testmejl   skicka ett testlarm
  python surfvakt.py --demo       bygg kartan med påhittat väder (inget nät, inga mejl)

Kräver bara Python 3.9+. Alla gränsvärden finns i spots.json.
"""
import argparse, html, json, math, os, smtplib, ssl, statistics, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

ROT = Path(__file__).resolve().parent
TZ = ZoneInfo("Europe/Stockholm")
STRECK = "N NNO NO ONO O OSO SO SSO S SSV SV VSV V VNV NV NNV".split()
DAGAR = "mån tis ons tors fre lör sön".split()
H = 3600


# ---------- små hjälpare ----------
def vaderstreck(grad):
    return STRECK[int((grad % 360) / 22.5 + 0.5) % 16]

def i_sektor(grad, sektor):
    a, b = sektor[0] % 360, sektor[1] % 360
    grad %= 360
    return a <= grad <= b if a <= b else (grad >= a or grad <= b)

def tal(x, dec=1):
    return f"{x:.{dec}f}".replace(".", ",")

def lokal(t):
    return datetime.fromtimestamp(t, TZ)

def dagtext(t):
    d = lokal(t)
    return f"{DAGAR[d.weekday()]} {d.day}/{d.month}"

def fonstertext(f):
    return f"{dagtext(f['start'])} kl {lokal(f['start']):%H}–{lokal(f['slut']):%H}"


# ---------- prognos: en funktion per vädertjänst ----------
# Varje källa ger {spot-id: {tid: {"vind", "vr", "byar", "temp", "vag", "vagr", "period"}}}. Fält som saknas utelämnas.
SMHI_URL = "https://opendata-download-metfcst.smhi.se/api/category/snow1g/version/1/geotype/point/lon/{lon}/lat/{lat}/data.json"
YR_VIND = "https://api.met.no/weatherapi/locationforecast/2.0/complete"
YR_VAG = "https://api.met.no/weatherapi/oceanforecast/2.0/complete"
DMI_URL = "https://opendataapi.dmi.dk/v1/forecastedr/collections/{samling}/position"
OM_VIND = "https://api.open-meteo.com/v1/forecast"
OM_VAG = "https://marine-api.open-meteo.com/v1/marine"

def kontakt():
    """YR kräver att programmet säger vem som frågar. På GitHub räcker projektets adress."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    return os.environ.get("KONTAKT", "").strip() or (f"https://github.com/{repo}" if repo else "")

def hamta_json(url, param=None):
    full = url + ("?" + urllib.parse.urlencode(param, safe=",", quote_via=urllib.parse.quote) if param else "")
    agent = f"surfvakt-skane/1.1 {kontakt()}".strip()
    for forsok in range(2):
        try:
            req = urllib.request.Request(full, headers={"User-Agent": agent, "Accept": "application/json, application/geo+json"})
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            fel = f"svar {e.code}"
            if e.code < 500 and e.code != 429:
                break
        except (OSError, ValueError) as e:
            fel = str(e)
        if forsok == 0:
            time.sleep(8)
    raise RuntimeError(f"{urllib.parse.urlsplit(url).netloc}: {fel}")

def _tid(text):
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())

def _num(v):
    """9999 och liknande betyder 'saknas' hos SMHI."""
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 9000 else None

def _lagg(rader, t, **falt):
    if t % H == 0:
        rader.setdefault(t, {}).update({k: v for k, v in ((k, _num(v)) for k, v in falt.items()) if v is not None})

def _per_spot(spots, *hamtare):
    """Kör varje hämtare för varje spot. Ger upp en tjänst efter tre fel i rad, så att en död server inte fäller resten."""
    ut, fel = {s["id"]: {} for s in spots}, []
    for hamta in hamtare:
        i_rad = 0
        for s in spots:
            try:
                hamta(s, ut[s["id"]])
                i_rad = 0
            except (RuntimeError, KeyError, TypeError, ValueError, AttributeError) as e:
                fel.append(f"{hamta.__name__.strip('_')} {s['namn']}: {e!r}")
                i_rad += 1
                if i_rad == 3:
                    break
    return ut, fel

def hamta_smhi(spots, nu):
    def vind(s, rader):
        for x in hamta_json(SMHI_URL.format(lat=s["hav"][0], lon=s["hav"][1]))["timeSeries"]:
            d = x["data"]
            _lagg(rader, _tid(x.get("time") or x["validTime"]), vind=d.get("wind_speed"), vr=d.get("wind_from_direction"),
                  byar=d.get("wind_speed_of_gust"), temp=d.get("air_temperature"))
    return _per_spot(spots, vind)

def hamta_yr(spots, nu):
    if not kontakt():
        return {}, ["YR hoppas över: ange KONTAKT (mejl eller webbadress), det kräver deras villkor"]
    def serie(url, s):
        for x in hamta_json(url, {"lat": s["hav"][0], "lon": s["hav"][1]})["properties"]["timeseries"]:
            yield _tid(x["time"]), x["data"]["instant"]["details"]
    def vind(s, rader):
        for t, d in serie(YR_VIND, s):
            _lagg(rader, t, vind=d.get("wind_speed"), vr=d.get("wind_from_direction"), byar=d.get("wind_speed_of_gust"), temp=d.get("air_temperature"))
    def vagor(s, rader):
        for t, d in serie(YR_VAG, s):
            _lagg(rader, t, vag=d.get("sea_surface_wave_height"), vagr=d.get("sea_surface_wave_from_direction"))
    return _per_spot(spots, vind, vagor)

def hamta_dmi(spots, nu):
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    def steg(samling, s, falt):
        svar = hamta_json(DMI_URL.format(samling=samling), {"coords": f"POINT({s['hav'][1]} {s['hav'][0]})", "crs": "crs84",
                          "parameter-name": falt, "datetime": f"{iso(nu - 6 * H)}/{iso(nu + 60 * H)}", "f": "GeoJSON"})
        for x in svar["features"]:
            yield _tid(x["properties"]["step"]), x["properties"]
    def vind(s, rader):
        for t, d in steg("harmonie_dini_sf", s, "wind-speed-10m,wind-dir-10m"):
            _lagg(rader, t, vind=d.get("wind-speed-10m"), vr=d.get("wind-dir-10m"))
    def vagor(s, rader):
        for t, d in steg("wam_dw", s, "significant-wave-height,mean-wave-dir,mean-wave-period"):
            _lagg(rader, t, vag=d.get("significant-wave-height"), vagr=d.get("mean-wave-dir"), period=d.get("mean-wave-period"))
        vand_vagriktning(rader)
    return _per_spot(spots, vind, vagor)

def vand_vagriktning(rader):
    """Vågmodeller anger ibland vart vågorna går, inte varifrån de kommer. Vid frisk vind ska våg- och vindriktning
    stämma ungefär: pekar de åt motsatta håll vänds vågriktningen 180 grader."""
    skillnad = [abs((d["vagr"] - d["vr"] + 180) % 360 - 180) for d in rader.values()
                if "vagr" in d and "vr" in d and d.get("vind", 0) >= 7]
    if len(skillnad) >= 3 and statistics.median(skillnad) > 120:
        for d in rader.values():
            if "vagr" in d:
                d["vagr"] = (d["vagr"] + 180) % 360

def open_meteo(vindmodeller, vagmodeller):
    """ECMWF och DWD hämtas via Open-Meteo. De ger också två dygns historik, som behövs för att räkna blåsttimmar."""
    def hamta(spots, nu):
        ut, fel = {s["id"]: {} for s in spots}, []
        for url, modeller, falt in ((OM_VIND, vindmodeller, {"vind": "wind_speed_10m", "vr": "wind_direction_10m", "byar": "wind_gusts_10m", "temp": "temperature_2m"}),
                                    (OM_VAG, vagmodeller, {"vag": "wave_height", "vagr": "wave_direction", "period": "wave_period"})):
            nyckel = next(iter(falt))
            for modell in modeller:          # nästa modell används bara för spots som ännu saknar värden
                kvar = [s for s in spots if sum(1 for t, d in ut[s["id"]].items() if t >= nu and nyckel in d) < 24]
                if not kvar:
                    break
                param = {"latitude": ",".join(str(s["hav"][0]) for s in kvar), "longitude": ",".join(str(s["hav"][1]) for s in kvar),
                         "hourly": ",".join(falt.values()), "models": modell, "timeformat": "unixtime", "timezone": "GMT",
                         "past_days": 2, "forecast_days": 4, "cell_selection": "sea"}
                if url == OM_VIND:
                    param["wind_speed_unit"] = "ms"
                try:
                    svar = hamta_json(url, param)
                    for s, p in zip(kvar, svar if isinstance(svar, list) else [svar]):
                        for i, t in enumerate(p["hourly"]["time"]):
                            _lagg(ut[s["id"]], t, **{k: p["hourly"][v][i] for k, v in falt.items()})
                except (RuntimeError, KeyError, TypeError, IndexError) as e:
                    fel.append(f"{modell}: {e!r}")
        return ut, fel
    return hamta

KALLOR = {"SMHI": hamta_smhi, "YR": hamta_yr, "DMI": hamta_dmi,
          "ECMWF": open_meteo(["ecmwf_ifs", "ecmwf_ifs025"], ["ecmwf_wam", "ecmwf_wam025"]),
          "DWD": open_meteo(["icon_seamless", "icon_eu"], ["ewam", "gwam"])}

def hamta_alla(spots, nu):
    """Frågar alla tjänster samtidigt. Den som inte svarar räknas bort."""
    svar = {}
    with ThreadPoolExecutor(len(KALLOR)) as pool:
        jobb = {namn: pool.submit(f, spots, nu) for namn, f in KALLOR.items()}
        for namn, j in jobb.items():
            try:
                svar[namn], fel = j.result()
            except Exception as e:           # ett oväntat svar från en tjänst får inte stoppa de andra
                svar[namn], fel = {}, [repr(e)]
            n = {k: sum(1 for r in svar[namn].values() if any(k in d for d in r.values())) for k in ("vind", "vag")}
            print(f"{namn:<6} vind för {n['vind']} av {len(spots)} ställen, vågor för {n['vag']}")
            for f in fel[:4]:
                print(f"  ! {f}", file=sys.stderr)
    return svar


# ---------- sammanläggning ----------
def medelriktning(grader):
    x = sum(math.cos(math.radians(g)) for g in grader)
    y = sum(math.sin(math.radians(g)) for g in grader)
    return math.degrees(math.atan2(y, x)) % 360

def ar_dag(lat, lon, t):
    """Solen över horisonten (ungefärlig formel, fel på någon minut)."""
    n = t / 86400 + 2440587.5 - 2451545.0
    g = math.radians((357.528 + 0.9856003 * n) % 360)
    lam = math.radians((280.46 + 0.9856474 * n + 1.915 * math.sin(g) + 0.02 * math.sin(2 * g)) % 360)
    eps = math.radians(23.439)
    dekl = math.asin(math.sin(eps) * math.sin(lam))
    ra = math.degrees(math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam)))
    tim = math.radians((280.46062 + 360.98564737 * n + lon - ra) % 360)
    la = math.radians(lat)
    return math.degrees(math.asin(math.sin(la) * math.sin(dekl) + math.cos(la) * math.cos(dekl) * math.cos(tim))) > -0.83

def lagg_samman(spots, svar, nu):
    """Medianen av källorna timme för timme (medelriktning för grader). Medianen gör att en källa som sticker ut inte styr."""
    ut = {}
    for s in spots:
        per = {namn: svar.get(namn, {}).get(s["id"], {}) for namn in svar}
        rader = []
        for i in range(-48, 61):
            t = nu + i * H
            d = {namn: r[t] for namn, r in per.items() if t in r}
            def alla(k):
                return [x[k] for x in d.values() if k in x]
            med = lambda k: statistics.median(alla(k)) if alla(k) else None
            if not alla("vind") or not alla("vr"):
                continue
            rader.append({"t": t, "vind": med("vind"), "vr": medelriktning(alla("vr")), "byar": med("byar") or med("vind"), "temp": med("temp"),
                          "dag": ar_dag(s["lat"], s["lon"], t), "vag": med("vag"),
                          "vagr": medelriktning(alla("vagr")) if alla("vagr") else None, "period": med("period"), "kallor": d})
        if sum(1 for x in rader if x["t"] >= nu) < 24:
            raise RuntimeError(f"Ingen vädertjänst gav en användbar vindprognos för {s['namn']}")
        ut[s["id"]] = rader
    return ut

def enighet(spot, x, allm):
    """Hur många källor som var för sig når gränserna den timmen."""
    vind = [d for d in x.get("kallor", {}).values() if "vind" in d and "vr" in d]
    vag = [d["vag"] for d in x.get("kallor", {}).values() if "vag" in d]
    return {"vind_ok": sum(1 for d in vind if i_sektor(d["vr"], spot["vind"]) and d["vind"] >= spot["min_vind"] - allm["vind_tolerans"]),
            "vind_n": len(vind), "vag_ok": sum(1 for v in vag if v >= spot["min_vag"]), "vag_n": len(vag),
            "vag_lagst": min(vag) if vag else None, "vag_hogst": max(vag) if vag else None}


# ---------- bedömning ----------
def bedom(spot, timmar, allm):
    """Lägger till per timme: blast (timmar i följd), fas, niva (0 nej, 1 surfbart, 2 bra), rent."""
    i_rad = glapp = 0
    senast_uppbyggt = None
    for x in timmar:
        blaser = i_sektor(x["vr"], spot["vind"]) and x["vind"] >= spot["min_vind"] - allm["vind_tolerans"]
        if blaser:
            i_rad, glapp = i_rad + 1, 0
        else:
            glapp += 1
            if glapp > 1:          # en enstaka svagare timme bryter inte uppbyggnaden
                i_rad = 0
        if i_rad >= spot["min_timmar"]:
            senast_uppbyggt = x["t"]
        x["blast"] = i_rad
        x["fas"] = None
        if senast_uppbyggt is not None and x["t"] - senast_uppbyggt <= allm["efter_timmar"] * H:
            x["fas"] = "under" if blaser else "efter"
        if x["vag"] is None:       # utan vågdata litar vi bara på vinden, och bara medan den blåser
            vag_ok = x["fas"] == "under"
        else:
            vag_ok = (x["vag"] >= spot["min_vag"]
                      and (x["period"] is None or x["period"] >= spot["min_period"])
                      and (x["vagr"] is None or i_sektor(x["vagr"], spot["vag"])))
        x["rent"] = x["vind"] <= allm["ren_vind_max"] or i_sektor(x["vr"], spot["franland"])
        x["niva"] = 0
        if x["fas"] and vag_ok:
            x["niva"] = 2 if x["vag"] is not None and x["vag"] >= spot["bra_vag"] else 1
    return timmar

def hitta_fonster(spot, timmar, nu, allm):
    slut = nu + allm["horisont_timmar"] * H
    bra = [x for x in timmar if nu <= x["t"] < slut and x["niva"] and (x["dag"] or not allm["bara_dagsljus"])]
    grupper = []
    for x in bra:
        if grupper and x["t"] - grupper[-1][-1]["t"] <= 2 * H:
            grupper[-1].append(x)
        else:
            grupper.append([x])
    ut = []
    for g in grupper:
        if (g[-1]["t"] - g[0]["t"]) / H + 1 < allm["minst_fonster_timmar"]:
            continue
        bast = max(g, key=lambda x: (x["niva"], x["rent"], x["vag"] or 0))
        vagor = [x["vag"] for x in g if x["vag"] is not None]
        varning = []
        if max(x["byar"] for x in g) >= allm["varna_byar"]:
            varning.append(f"byar upp till {max(x['byar'] for x in g):.0f} m/s")
        if vagor and max(vagor) > spot["max_vag"]:
            varning.append("kan bli för stort")
        if not vagor:
            varning.append("vågprognos saknas, bedömt på vinden")
        ut.append({"spot": spot["id"], "namn": spot["namn"], "start": g[0]["t"], "slut": g[-1]["t"] + H,
                   "niva": max(x["niva"] for x in g), "bast": bast["t"], "bast_rent": bast["rent"],
                   "bast_fas": bast["fas"], "bast_blast": bast["blast"],
                   "vag_min": min(vagor) if vagor else None, "vag_max": max(vagor) if vagor else None,
                   "period": bast["period"], "vind_min": min(x["vind"] for x in g), "vind_max": max(x["vind"] for x in g),
                   "vr": bast["vr"], "temp": bast["temp"], "varning": varning, "enighet": enighet(spot, bast, allm)})
    return ut


# ---------- vad är nytt sedan förra mejlet? ----------
MARGINAL = 3 * H

def nya_fonster(fonster, larmade, nu):
    """Ger (fönster att mejla, uppdaterat minne). Samma fönster mejlas en gång till bara om det blivit 'bra'."""
    minne = [dict(m) for m in larmade if m["slut"] > nu - 24 * H]
    nya = []
    for f in fonster:
        kand = [m for m in minne if m["spot"] == f["spot"] and f["start"] < m["slut"] + MARGINAL and f["slut"] > m["start"] - MARGINAL
                and lokal(m["start"]).date() == lokal(f["start"]).date()]
        if not kand or max(m["niva"] for m in kand) < f["niva"]:
            nya.append(f)
        post = {"spot": f["spot"], "start": min([f["start"]] + [m["start"] for m in kand]),
                "slut": max([f["slut"]] + [m["slut"] for m in kand]),
                "niva": max([f["niva"]] + [m["niva"] for m in kand])}
        minne = [m for m in minne if m not in kand] + [post]
    return nya, minne


# ---------- mejl ----------
def vagtext(f):
    if f["vag_max"] is None:
        return "våghöjd okänd"
    a, b = tal(f["vag_min"]), tal(f["vag_max"])
    return f"{a} m" if a == b else f"{a}–{b} m"

def fastext(f):
    if f["bast_fas"] == "under":
        s = f"Pålandsvinden har då legat på i {f['bast_blast']} timmar"
    else:
        s = "Vinden har då mojnat eller vridit, men vågorna ligger kvar"
    return s + (" och ytan bör vara ren." if f["bast_rent"] else ".")

def enighetstext(f, spot):
    e, delar = f["enighet"], []
    if f["bast_fas"] == "under" and e["vind_n"]:
        delar.append(f"{e['vind_ok']} av {e['vind_n']} källor ger rätt vind")
    if e["vag_n"]:
        spann = "" if e["vag_n"] == 1 else f" (de anger {tal(e['vag_lagst'])}–{tal(e['vag_hogst'])} m)"
        delar.append(f"{e['vag_ok']} av {e['vag_n']} {'' if delar else 'källor '}ger vågor på minst {tal(spot['min_vag'])} m{spann}")
    return (" och ".join(delar) + ".") if delar else ""

def bygg_mejl(fonster, spots, karta, kallor=()):
    fonster = sorted(fonster, key=lambda f: (f["start"], -f["niva"]))
    info = {s["id"]: s["info"] for s in spots}
    spot = {s["id"]: s for s in spots}
    kalltext = "Sammanvägd prognos från " + ", ".join(kallor) if kallor else "Sammanvägd prognos"
    f0 = fonster[0]
    namn = list(dict.fromkeys(f["namn"] for f in fonster))
    if len(fonster) == 1:
        amne = f"Surf: {f0['namn']} {fonstertext(f0)}, {vagtext(f0)}"
    else:
        amne = f"Surf: {', '.join(namn[:3])}" + (f" och {len(namn) - 3} till" if len(namn) > 3 else "") + f", från {dagtext(f0['start'])}"
    text, kort = [], []
    for f in fonster:
        grad = "Bra" if f["niva"] == 2 else "Surfbart"
        vind = f"{vaderstreck(f['vr'])} {f['vind_min']:.0f}–{f['vind_max']:.0f} m/s"
        period = f", period {f['period']:.0f} s" if f["period"] else ""
        bast = f"Bäst omkring kl {lokal(f['bast']):%H}. {fastext(f)}"
        enig = enighetstext(f, spot[f["spot"]])
        varn = f"Se upp: {', '.join(f['varning'])}." if f["varning"] else ""
        text.append("\n".join(filter(None, [f"{f['namn']}, {fonstertext(f)} ({grad.lower()})",
                    f"  Vågor {vagtext(f)}{period}. Vind {vind}.", f"  {bast}", f"  {enig}" if enig else "", f"  {info[f['spot']]}", f"  {varn}" if varn else ""])))
        e = html.escape
        farg, ink = ("#e8452c", "#ffffff") if f["niva"] == 2 else ("#ffc928", "#10292f")
        kort.append(f"""<tr><td style="padding:0 0 14px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eef4f4;border-radius:6px"><tr><td style="padding:16px 18px">
<span style="background:{farg};color:{ink};border-radius:4px;padding:2px 8px;font-size:13px;font-weight:bold">{grad}</span>
<div style="font-size:22px;font-weight:bold;margin:8px 0 2px">{e(f['namn'])}</div>
<div style="font-size:17px">{e(fonstertext(f))}</div>
<div style="margin-top:10px"><b>{e(vagtext(f))}</b>{e(period)} &nbsp; <b>{e(vind)}</b></div>
<div style="margin-top:6px">{e(bast)}</div><div style="margin-top:6px">{e(enig)}</div><div style="margin-top:6px;color:#4a6268">{e(info[f['spot']])}</div>
{f'<div style="margin-top:6px;color:#b3261e"><b>{e(varn)}</b></div>' if varn else ''}</td></tr></table></td></tr>""")
    lank = f"Karta och timme för timme: {karta}\n" if karta else ""
    fot = "Prognosen kan ändras. Kolla kartan igen innan du åker, och surfa inte ensam."
    plain = "Inom två dygn ser det ut att gå att surfa här:\n\n" + "\n\n".join(text) + f"\n\n{lank}{fot}\n{kalltext}.\n"
    knapp = f'<p style="margin:6px 0 18px"><a href="{html.escape(karta)}" style="background:#0b5563;color:#fff;padding:11px 18px;border-radius:5px;text-decoration:none;font-weight:bold">Öppna kartan</a></p>' if karta else ""
    rik = f"""<div style="font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:1.45;color:#10292f;max-width:560px">
<p>Inom två dygn ser det ut att gå att surfa här:</p><table role="presentation" width="100%" cellpadding="0" cellspacing="0">{''.join(kort)}</table>{knapp}
<p style="color:#4a6268;font-size:13px">{fot}<br>{html.escape(kalltext)}.</p></div>"""
    return amne, plain, rik

def logga_in(s, konto, losen, vard):
    """Ett enda inloggningsförsök. smtplib.login provar annars flera metoder, och då kan servern lägga på
    så att det riktiga svaret (fel lösenord) försvinner bakom 'Connection unexpectedly closed'."""
    s.ehlo_or_helo_if_needed()
    try:
        if "PLAIN" in s.esmtp_features.get("auth", "").upper().split():
            s.user, s.password = konto, losen
            s.auth("PLAIN", s.auth_plain)
        else:
            s.login(konto, losen)
    except smtplib.SMTPAuthenticationError as e:
        rad = " ".join(e.smtp_error.decode("utf-8", "replace").split()) if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
        tips = ("Kontrollera att SMTP_USER är hela Gmail-adressen och att SMTP_PASSWORD är ett applösenord från just det kontot, "
                "inte ditt vanliga lösenord.") if "gmail" in vard else "Kontrollera SMTP_USER och SMTP_PASSWORD."
        raise RuntimeError(f"{vard} nekade inloggningen ({e.smtp_code}). {tips} Serverns svar: {rad[:200]}") from None

def skicka(amne, plain, rik):
    till, konto = (os.environ.get(k, "").strip() for k in ("MAIL_TILL", "SMTP_USER"))
    vard = os.environ.get("SMTP_HOST", "").strip() or "smtp.gmail.com"
    port = int(os.environ.get("SMTP_PORT", "").strip() or 465)
    losen = os.environ.get("SMTP_PASSWORD", "").strip()
    if "gmail" in vard:
        losen = "".join(losen.split())       # Google visar applösenordet i grupper med mellanslag
    saknas = [k for k, v in (("MAIL_TILL", till), ("SMTP_USER", konto), ("SMTP_PASSWORD", losen)) if not v]
    if saknas:
        raise RuntimeError("Mejlinställningar saknas: " + ", ".join(saknas))
    if "@" not in till:
        raise RuntimeError("MAIL_TILL är ingen mejladress")
    if "gmail" in vard:
        if "@" not in konto:
            raise RuntimeError("SMTP_USER ska vara hela Gmail-adressen, med @gmail.com")
        if not (len(losen) == 16 and losen.isascii() and losen.isalpha()):
            raise RuntimeError("SMTP_PASSWORD ser inte ut som ett applösenord från Google (16 bokstäver). "
                               "Det vanliga lösenordet fungerar inte. Skapa ett på https://myaccount.google.com/apppasswords")
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = amne, f"Surfvakt Skåne <{konto}>", till
    m.set_content(plain)
    m.add_alternative(rik, subtype="html")
    ctx = ssl.create_default_context()
    portar = [465, 587] if "gmail" in vard and port == 465 else [port]
    for p in portar:                         # lägger servern på innan mejlet skickats provas nästa port
        steg = "anslutningen"
        try:
            with (smtplib.SMTP_SSL(vard, p, context=ctx, timeout=30) if p == 465 else smtplib.SMTP(vard, p, timeout=30)) as s:
                if p != 465:
                    s.starttls(context=ctx)
                steg = "inloggningen"
                logga_in(s, konto, losen, vard)
                steg = "sändningen"
                s.send_message(m)
            return
        except (smtplib.SMTPServerDisconnected, OSError) as e:
            if steg == "sändningen" or p == portar[-1]:
                raise RuntimeError(f"{vard} port {p} bröt vid {steg}: {e}") from e
            print(f"{vard} port {p} bröt vid {steg}, provar port {portar[portar.index(p) + 1]}.")


# ---------- larm via GitHub: ett ärende som nämner ägaren, så att GitHub mejlar det ----------
def till_markdown(plain):
    rader, ut = plain.strip().split("\n"), []
    for i, r in enumerate(rader):
        if r.startswith("  "):
            ut.append("- " + r.strip())
        elif i + 1 < len(rader) and rader[i + 1].startswith("  "):
            ut += ["### " + r, ""]
        else:
            ut.append(r)
    return "\n".join(ut)

def skapa_arende(amne, plain):
    repo, token = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_TOKEN", "")
    if "/" not in repo or not token:
        raise RuntimeError("Larm via GitHub fungerar bara när programmet körs i GitHub Actions")
    # Omnämnandet är det som får GitHub att mejla ägaren.
    data = {"title": amne, "body": f"{till_markdown(plain)}\n\nLarm till @{repo.split('/')[0]}"}
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/issues", data=json.dumps(data).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                          "Content-Type": "application/json", "User-Agent": "surfvakt-skane/1.2"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print(f"Ärende skapat: {json.load(r)['html_url']}")
    except urllib.error.HTTPError as e:
        tips = {403: "Raden 'issues: write' saknas troligen i .github/workflows/surfvakt.yml.",
                410: "Ärenden är avstängda. Slå på Issues under Settings, General, Features."}.get(e.code, "")
        raise RuntimeError(f"GitHub kunde inte skapa larmet (svar {e.code}). {tips}".strip()) from None

def larma(amne, plain, rik):
    if os.environ.get("LARM", "").strip().lower() == "github":
        skapa_arende(amne, plain)
    else:
        skicka(amne, plain, rik)


# ---------- karta ----------
def bygg_karta(spots, allm, prognos, fonster, nu, mal, kallor, demo=False):
    ut = {"skapad": int(time.time()) if not demo else nu, "nu": nu, "demo": demo, "allmant": allm, "kallor": kallor, "spots": []}
    r = lambda v, d: None if v is None else round(v, d)
    for s in spots:
        tim = [x for x in prognos[s["id"]] if nu <= x["t"] <= nu + allm["horisont_timmar"] * H]
        ut["spots"].append({**{k: v for k, v in s.items() if k != "hav"},
            "fonster": [f for f in fonster if f["spot"] == s["id"]],
            "timmar": [[x["t"], r(x["vind"], 1), round(x["vr"]), r(x["byar"], 1), r(x["vag"], 2), r(x["vagr"], 0), r(x["period"], 1),
                        int(x["dag"]), x["niva"], x["fas"], x["blast"], int(x["rent"]), r(x["temp"], 0),
                        [[r(k.get("vind"), 1), r(k.get("vr"), 0), r(k.get("vag"), 2)] if (k := x["kallor"].get(n)) else 0 for n in kallor]] for x in tim]})
    data = json.dumps(ut, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    mall = (ROT / "karta" / "mall.html").read_text(encoding="utf-8")
    mal.mkdir(parents=True, exist_ok=True)
    (mal / "index.html").write_text(mall.replace("__DATA__", data), encoding="utf-8")


# ---------- påhittat väder för --demo och testerna ----------
def demoprognos(spots, nu):
    """Ett lågtryck passerar: hård sydost, sydväst och sedan nordväst under två dygn. Fem låtsaskällor som skiljer sig lite."""
    vader = [(-48, 90, 5), (-20, 110, 9), (-12, 120, 13), (-4, 130, 13), (0, 185, 12), (4, 205, 13), (9, 225, 14),
             (12, 285, 14), (27, 310, 15), (32, 320, 11), (40, 330, 5), (60, 340, 4)]
    def vid(i):
        for (a, r1, v1), (b, r2, v2) in zip(vader, vader[1:]):
            if a <= i <= b:
                k = (i - a) / (b - a)
                return r1 + (r2 - r1) * k, v1 + (v2 - v1) * k
        return vader[-1][1:]
    ut = {}
    for j, s in enumerate(spots):
        mitt = (s["vag"][0] + ((s["vag"][1] - s["vag"][0]) % 360) / 2) % 360
        vag = 0.3
        for i in range(-48, 61):
            t = nu + i * H
            grad, v = vid(i)
            v += 0.5 * math.sin(i * 0.9 + j)
            avst = abs((grad - mitt + 180) % 360 - 180)
            mal = 0.2 + 0.0085 * v * v * max(0, math.cos(math.radians(min(avst, 90)))) ** 0.5
            vag += (mal - vag) * (0.22 if mal > vag else 0.13)
            vr = grad if avst < 60 else (mitt + (25 if (grad - mitt) % 360 < 180 else -25)) % 360
            for n, (namn, kv, kr, kh) in enumerate((("SMHI", 1.03, 4, None), ("YR", .95, -5, None), ("DMI", 1.0, 2, 1.06), ("ECMWF", .92, -9, .9), ("DWD", 1.08, 7, 1.0))):
                skakning = 1 + 0.05 * math.sin(i * 0.45 + j + n * 2.1)
                d = {"vind": v * kv * skakning, "vr": (grad + kr) % 360, "byar": v * kv * 1.38, "temp": 6.0}
                if kh:
                    d.update(vag=vag * kh * skakning, vagr=vr % 360, period=2.6 + 1.5 * math.sqrt(vag))
                ut.setdefault(namn, {}).setdefault(s["id"], {})[t] = d
    return ut


def kor(arg):
    konf = json.loads((ROT / "spots.json").read_text(encoding="utf-8"))
    spots, allm = konf["spots"], konf["allmant"]
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    karta = os.environ.get("KARTA_URL", "").strip()
    if not karta and "/" in repo:
        agare, namn = repo.split("/", 1)
        karta = f"https://{agare.lower()}.github.io/" + ("" if namn.lower() == f"{agare.lower()}.github.io" else f"{namn}/")

    if arg.testmejl:
        t = "Larmen fungerar. Du får ett mejl hit när något av surfställena ser bra ut inom två dygn."
        lank = f"\n\nKarta: {karta}" if karta else ""
        larma("Surfvakt Skåne: testlarm", t + lank, f"<p>{t}</p>" + (f'<p><a href="{html.escape(karta)}">Öppna kartan</a></p>' if karta else ""))
        print("Testlarm skickat.")
        return 0

    nu = int(time.time()) // H * H
    if arg.demo:
        nu = int(datetime(2026, 12, 23, 8, tzinfo=TZ).timestamp())
        svar = demoprognos(spots, nu)
    else:
        svar = hamta_alla(spots, nu)
    prognos = lagg_samman(spots, svar, nu)
    kallor = [n for n in KALLOR if any(svar.get(n, {}).values())]
    fonster = []
    for s in spots:
        bedom(s, prognos[s["id"]], allm)
        fonster += hitta_fonster(s, prognos[s["id"]], nu, allm)
    bygg_karta(spots, allm, prognos, fonster, nu, ROT / "site", kallor, arg.demo)
    for f in sorted(fonster, key=lambda f: f["start"]):
        print(f"{f['namn']:<15} {fonstertext(f):<22} {'bra' if f['niva'] == 2 else 'surfbart':<9} {vagtext(f)}")
    if not fonster:
        print("Inget surfbart de närmaste två dygnen.")
    if arg.demo:
        return 0

    minnesfil = ROT / "larmade.json"
    minne = json.loads(minnesfil.read_text(encoding="utf-8")) if minnesfil.exists() else {}
    nya, larmade = nya_fonster(fonster, minne.get("larmade", []), nu)
    if nya:
        amne, plain, rik = bygg_mejl(nya, spots, karta, kallor)
        if arg.torrkor:
            print(f"\n--- Mejlet som skulle ha skickats ---\nÄmne: {amne}\n\n{plain}")
            return 0
        larma(amne, plain, rik)
        print(f"Larm skickat om {len(nya)} nya surffönster.")
    if not arg.torrkor:
        # Månaden sparas så att GitHub ser aktivitet och inte stänger av schemat efter 60 dagar.
        minnesfil.write_text(json.dumps({"manad": f"{lokal(nu):%Y-%m}", "larmade": larmade}, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Surfvakt Skåne")
    for flagga, hj in (("--torrkor", "skriv ut mejlet i stället för att skicka"), ("--testmejl", "skicka ett testlarm"),
                       ("--demo", "bygg kartan med påhittat väder")):
        p.add_argument(flagga, action="store_true", help=hj)
    try:
        sys.exit(kor(p.parse_args()))
    except (RuntimeError, OSError, smtplib.SMTPException) as e:
        print(f"FEL: {e}", file=sys.stderr)
        sys.exit(1)
