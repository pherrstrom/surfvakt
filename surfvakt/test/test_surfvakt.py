"""Kör: python -m unittest discover test"""
import argparse, io, json, os, shutil, socketserver, sys, tempfile, threading, unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import surfvakt as sv

KONF = json.loads((sv.ROT / "spots.json").read_text(encoding="utf-8"))
ALLM = KONF["allmant"]
SPOT = {s["id"]: s for s in KONF["spots"]}
NU = 1_766_473_200   # en hel timme
H = 3600

def rad(i, vind=12, vr=205, vag=1.4, vagr=210, period=4.5, dag=True, byar=15):
    return {"t": NU + i * H, "vind": vind, "vr": vr, "byar": byar, "temp": 5, "dag": dag, "vag": vag, "vagr": vagr, "period": period}

def fonster(sid, rader):
    sv.bedom(SPOT[sid], rader, ALLM)
    return sv.hitta_fonster(SPOT[sid], rader, NU, ALLM)

class Bedomning(unittest.TestCase):
    def test_sektor_over_norr(self):
        self.assertTrue(sv.i_sektor(5, [315, 45])); self.assertFalse(sv.i_sektor(180, [315, 45]))
        self.assertTrue(sv.i_sektor(360, [255, 360])); self.assertEqual(sv.vaderstreck(359), "N")

    def test_kaseberga_ssv_racker(self):
        f = fonster("kaseberga", [rad(i) for i in range(-6, 8)])
        self.assertEqual(len(f), 1); self.assertEqual((f[0]["start"], f[0]["slut"], f[0]["niva"]), (NU, NU + 8 * H, 2))

    def test_fel_riktning_for_svagt_eller_for_smatt(self):
        self.assertEqual(fonster("kaseberga", [rad(i, vr=300) for i in range(-6, 8)]), [])
        self.assertEqual(fonster("kaseberga", [rad(i, vind=8) for i in range(-6, 8)]), [])
        self.assertEqual(fonster("kaseberga", [rad(i, vag=0.9) for i in range(-6, 8)]), [])

    def test_vinden_maste_ligga_pa(self):
        f = fonster("kaseberga", [rad(i, vind=12 if i >= 2 else 4) for i in range(-6, 10)])
        self.assertEqual(f[0]["start"], NU + 4 * H)      # tredje timmen i rad

    def test_molle_behover_halvt_dygn(self):
        kort = [rad(i, vr=300, vagr=300, vind=14 if -4 <= i < 5 else 3) for i in range(-20, 12)]
        lang = [rad(i, vr=300, vagr=300, vind=14 if -14 <= i < 5 else 3) for i in range(-20, 12)]
        self.assertEqual(fonster("molle", kort), []); self.assertEqual(len(fonster("molle", lang)), 1)

    def test_efter_blasten_rent(self):
        r = [rad(i, vr=100, vagr=100) if i < 0 else rad(i, vind=4, vr=260, vag=1.1, vagr=100) for i in range(-8, 6)]
        f = fonster("vik", r)
        self.assertEqual(len(f), 1); self.assertEqual(f[0]["bast_fas"], "efter"); self.assertTrue(f[0]["bast_rent"])

    def test_morker_och_tvadygnsgrans(self):
        self.assertEqual(fonster("kaseberga", [rad(i, dag=False) for i in range(-6, 8)]), [])
        self.assertEqual(fonster("kaseberga", [rad(i) for i in range(48, 60)]), [])

    def test_saknad_vagdata(self):
        f = fonster("kaseberga", [rad(i, vag=None, vagr=None, period=None) for i in range(-6, 8)])
        self.assertIn("vågprognos saknas", f[0]["varning"][0])
        self.assertIn("våghöjd okänd", sv.bygg_mejl(f, KONF["spots"], "")[1])

class Minne(unittest.TestCase):
    def test_samma_fonster_mejlas_en_gang(self):
        f = fonster("kaseberga", [rad(i, vag=1.1) for i in range(-6, 8)])
        nya, m = sv.nya_fonster(f, [], NU); self.assertEqual(len(nya), 1)
        flyttat = [{**f[0], "start": f[0]["start"] + 2 * H}]
        nya, m = sv.nya_fonster(flyttat, m, NU); self.assertEqual(nya, []); self.assertEqual(len(m), 1)
        nya, m = sv.nya_fonster([{**f[0], "niva": 2}], m, NU); self.assertEqual(len(nya), 1)   # uppgraderat till bra
        nya, m = sv.nya_fonster([], m, NU + 72 * H); self.assertEqual(m, [])

def tjanster(url, param=None, vind=13, riktning=205, vag=1.4, trasiga=()):
    """Låtsasversioner av tjänsterna, i de format de själva dokumenterar."""
    for namn in trasiga:
        if namn in url:
            raise RuntimeError(f"{namn}: svar 503")
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    framat = [NU + i * H for i in range(0, 60)]
    if "smhi" in url:
        return {"timeSeries": [{"time": iso(t), "data": {"wind_speed": vind + 1, "wind_from_direction": riktning, "wind_speed_of_gust": 22,
                                "air_temperature": 9999}} for t in framat]}
    if "locationforecast" in url:
        return {"properties": {"timeseries": [{"time": iso(t), "data": {"instant": {"details": {"wind_speed": vind - 1, "wind_from_direction": riktning + 6}}}} for t in framat]}}
    if "oceanforecast" in url:
        raise RuntimeError("api.met.no: svar 422")
    if "harmonie" in url:
        return {"features": [{"properties": {"step": iso(t), "wind-speed-10m": vind, "wind-dir-10m": riktning}} for t in framat]}
    if "wam_dw" in url:       # riktning dit vågorna går, 180 grader fel
        return {"features": [{"properties": {"step": iso(t), "significant-wave-height": vag + .2, "mean-wave-dir": riktning - 180, "mean-wave-period": 4.4}} for t in framat]}
    if param["models"] == "ecmwf_wam":
        raise RuntimeError("marine-api.open-meteo.com: svar 400")
    tid = [NU + i * H for i in range(-48, 72)]
    h = {"time": tid, "wind_speed_10m": vind, "wind_direction_10m": riktning, "wind_gusts_10m": 20, "temperature_2m": 5,
         "wave_height": vag, "wave_direction": riktning + 4, "wave_period": 4.5}
    n = len(param["latitude"].split(","))
    p = {"hourly": {k: v if k == "time" else [v] * len(tid) for k, v in h.items() if k == "time" or k in param["hourly"].split(",")}}
    return [p] * n if n > 1 else p

MILJO = {"MAIL_TILL": "till@example.com", "SMTP_USER": "fran@example.com", "SMTP_PASSWORD": "abcd efgh\u00a0ijkl mnop", "GITHUB_REPOSITORY": "Anna/surfvakt",
         "SMTP_HOST": "", "SMTP_PORT": "", "KONTAKT": ""}

@mock.patch.dict(os.environ, MILJO)
@mock.patch.object(sv.time, "sleep", lambda s: None)
@mock.patch("sys.stderr", new_callable=io.StringIO)
class Kallor(unittest.TestCase):
    def hamta(self, **kw):
        with mock.patch.object(sv, "hamta_json", lambda u, p=None: tjanster(u, p, **kw)), mock.patch("builtins.print"):
            svar = sv.hamta_alla(KONF["spots"], NU)
            return svar, sv.lagg_samman(KONF["spots"], svar, NU)

    def test_alla_laggs_samman(self, _):
        svar, ihop = self.hamta()
        x = next(x for x in ihop["kaseberga"] if x["t"] == NU + 5 * H)
        self.assertEqual(sorted(x["kallor"]), sorted(sv.KALLOR))
        self.assertEqual(x["vind"], 13)                                   # median av 14, 12, 13, 13, 13
        self.assertAlmostEqual(x["vr"], 206.2, 1)
        self.assertEqual(svar["DMI"]["kaseberga"][NU]["vagr"], 205)       # vänd rätt
        self.assertEqual(x["vag"], 1.4); self.assertEqual(x["temp"], 5)   # SMHI:s 9999 räknas inte
        self.assertNotIn("vag", svar["YR"]["kaseberga"][NU])
        e = sv.enighet(SPOT["kaseberga"], x, ALLM); self.assertEqual((e["vind_ok"], e["vind_n"], e["vag_n"]), (5, 5, 3))

    def test_en_kalla_racker(self, _):
        svar, ihop = self.hamta(trasiga=("smhi", "met.no", "open-meteo"))
        self.assertEqual(list(ihop["vik"][5]["kallor"]), ["DMI"])

    def test_alla_nere(self, _):
        with self.assertRaises(RuntimeError):
            self.hamta(trasiga=("smhi", "met.no", "open-meteo", "dmi"))

    def test_yr_kraver_kontakt(self, _):
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": ""}):
            self.assertEqual(sv.hamta_yr(KONF["spots"], NU)[0], {})

    def test_medelriktning_over_norr(self, _):
        self.assertEqual(sv.vaderstreck(sv.medelriktning([350, 10])), "N")

    def test_kedjan(self, _):
        tmp = Path(tempfile.mkdtemp()); shutil.copy(sv.ROT / "spots.json", tmp); shutil.copytree(sv.ROT / "karta", tmp / "karta")
        arg = argparse.Namespace(torrkor=False, testmejl=False, demo=False)
        with mock.patch.object(sv, "ROT", tmp), mock.patch.object(sv, "hamta_json", tjanster), mock.patch.object(sv.time, "time", lambda: NU + 60), \
             mock.patch.object(sv.smtplib, "SMTP_SSL") as smtp, mock.patch("builtins.print"):
            sv.kor(arg); sv.kor(arg)
        skickat = smtp.return_value.__enter__.return_value.send_message.call_args_list
        self.assertEqual(len(skickat), 1)                   # andra körningen är tyst
        m = skickat[0].args[0]
        self.assertEqual(m["To"], "till@example.com"); self.assertIn("Kåseberga", m["Subject"])
        text = m.get_body(("plain",)).get_content()
        self.assertIn("https://anna.github.io/surfvakt/", text); self.assertIn("5 av 5 källor ger rätt vind", text)
        self.assertIn("SMHI, YR, DMI, ECMWF, DWD", text); self.assertNotIn("Mölle", text)
        sida = (tmp / "site" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("__DATA__", sida); self.assertNotIn("example.com", sida)
        shutil.rmtree(tmp)

class NekandeServer(socketserver.StreamRequestHandler):
    """Nekar första inloggningen och lägger på vid ett andra försök, som Gmail kan göra."""
    def handle(self):
        svara = lambda t: self.wfile.write(t.encode() + b"\r\n")
        svara("220 test"); forsok = 0
        for rad in self.rfile:
            if rad.upper().startswith(b"EHLO"):
                svara("250-test"); svara("250 AUTH LOGIN PLAIN")
            elif rad.upper().startswith(b"AUTH"):
                forsok += 1
                if forsok > 1:
                    return
                svara("535 5.7.8 Username and Password not accepted")
            else:
                svara("221 hej"); return

class Mejl(unittest.TestCase):
    def test_nekad_inloggning_visas_i_klartext(self):
        with socketserver.ThreadingTCPServer(("127.0.0.1", 0), NekandeServer) as srv:
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            with sv.smtplib.SMTP(*srv.server_address) as s, self.assertRaisesRegex(RuntimeError, "nekade inloggningen.*535.*applösenord"):
                sv.logga_in(s, "a@gmail.com", "fel", "smtp.gmail.com")
            srv.shutdown()

    def test_vanligt_losenord_avslojas_utan_att_skrivas_ut(self):
        with mock.patch.dict(os.environ, {**MILJO, "SMTP_PASSWORD": "Hemligt123!"}):
            with self.assertRaisesRegex(RuntimeError, "applösenord") as f:
                sv.skicka("a", "b", "c")
        self.assertNotIn("Hemligt", str(f.exception))

    def test_provar_nasta_port(self):
        with mock.patch.dict(os.environ, MILJO), mock.patch("builtins.print"), mock.patch.object(sv, "logga_in") as inlogg, \
             mock.patch.object(sv.smtplib, "SMTP_SSL", side_effect=sv.smtplib.SMTPServerDisconnected("stängd")), mock.patch.object(sv.smtplib, "SMTP") as smtp:
            sv.skicka("a", "b", "c")
        self.assertEqual(smtp.call_args.args[1], 587); self.assertEqual(inlogg.call_args.args[2], "abcdefghijklmnop")
        smtp.return_value.__enter__.return_value.send_message.assert_called_once()

@mock.patch.dict(os.environ, {"LARM": "github", "GITHUB_REPOSITORY": "Anna/surfvakt", "GITHUB_TOKEN": "hemlig"})
class GithubLarm(unittest.TestCase):
    def test_arende_namner_agaren(self):
        f = fonster("kaseberga", [rad(i) for i in range(-6, 8)])
        with mock.patch.object(sv.urllib.request, "urlopen") as u, mock.patch.object(sv, "skicka") as mejl, mock.patch("builtins.print"):
            u.return_value.__enter__.return_value = io.StringIO('{"html_url": "x"}')
            sv.larma(*sv.bygg_mejl(f, KONF["spots"], "https://anna.github.io/surfvakt/", ["SMHI", "DMI"]))
        mejl.assert_not_called()
        req = u.call_args.args[0]; d = json.loads(req.data)
        self.assertEqual(req.full_url, "https://api.github.com/repos/Anna/surfvakt/issues"); self.assertEqual(req.method, "POST")
        self.assertIn("Kåseberga", d["title"]); self.assertIn("### Kåseberga", d["body"]); self.assertIn("@Anna", d["body"])
        self.assertIn("\n- Vågor 1,4 m", d["body"]); self.assertNotIn("hemlig", d["body"])

    def test_begripligt_fel(self):
        fel = sv.urllib.error.HTTPError("u", 410, "Gone", {}, io.BytesIO(b""))
        with mock.patch.object(sv.urllib.request, "urlopen", side_effect=fel), self.assertRaisesRegex(RuntimeError, "Slå på Issues"):
            sv.skapa_arende("a", "b")

if __name__ == "__main__":
    unittest.main()
