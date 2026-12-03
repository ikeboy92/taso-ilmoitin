#!/usr/bin/env python3
"""
Taso-ilmoitin (pilviversio, GitHub Actions).
Yksi ajo = yksi tarkistus. GitHub ajaa tämän automaattisesti noin 5 minuutin välein.
Tunnukset luetaan GitHubin salaisuuksista (Secrets), ei koskaan tästä tiedostosta.
"""

import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

TASO_URL = os.environ["TASO_URL"]
USERNAME = os.environ["TASO_USER"]
PASSWORD = os.environ["TASO_PASS"]
NTFY_TOPIC = os.environ["NTFY_TOPIC"]
TESTI = os.getenv("TESTI", "").lower() == "true"

# Peli huomioidaan vain jos rivillä on jokin näistä sanoista. Tyhjä lista = kaikki.
SUODATIN = ["Pohjoinen"]

TILA = Path("tila/nahdyt.json")
PAIVA_RE = re.compile(r"\b(Ma|Ti|Ke|To|Pe|La|Su)\s+\d{1,2}\.\d{1,2}\.\d{4}")


def ilmoita(otsikko: str, viesti: str):
    try:
        requests.post(
            f"https://ntfy.sh/{NTFY_TOPIC}",
            data=viesti.encode("utf-8"),
            headers={"Title": otsikko, "Priority": "high", "Click": TASO_URL, "Tags": "soccer"},
            timeout=15,
        )
    except requests.RequestException as e:
        print("Ilmoituksen lähetys epäonnistui:", type(e).__name__)


def sivun_otsikko(html: str) -> str:
    try:
        t = BeautifulSoup(html, "html.parser").title
        return t.get_text(strip=True)[:60] if t else "(ei otsikkoa)"
    except Exception:
        return "?"


def etsi_lomake(html: str):
    soup = BeautifulSoup(html, "html.parser")
    for f in soup.find_all("form"):
        if f.find("input", {"type": "password"}):
            return f
    return None


def laheta_lomake(s: requests.Session, lomake, sivun_osoite: str):
    data = {}
    for inp in lomake.find_all("input"):
        nimi = inp.get("name")
        if not nimi:
            continue
        tyyppi = (inp.get("type") or "text").lower()
        if tyyppi == "password":
            data[nimi] = PASSWORD
        elif tyyppi in ("text", "email") and nimi not in data:
            data[nimi] = USERNAME
        elif tyyppi in ("hidden", "submit") and inp.get("value") is not None:
            data[nimi] = inp.get("value")
        elif tyyppi == "checkbox" and "remember" in nimi.lower():
            data[nimi] = inp.get("value") or "on"
    osoite = urljoin(sivun_osoite, lomake.get("action") or sivun_osoite)
    kentat = [f"{(i.get('name') or '?')}:{(i.get('type') or 'text')}" for i in lomake.find_all("input")]
    print("Lomakkeen kentät:", ", ".join(kentat), "| tapa:", (lomake.get("method") or "get").upper(),
          "| polku:", urlparse(osoite).path[:40])
    v = s.post(osoite, data=data, timeout=30, allow_redirects=True)
    print("Kirjautumislomakkeen lähetys ->", v.status_code)
    v.raise_for_status()


def onko_pelilista(html: str) -> bool:
    k = BeautifulSoup(html, "html.parser")
    return any(tr.find("input", {"type": "checkbox"}) for tr in k.find_all("tr"))


def etsi_erotuomarilinkki(html: str):
    """Etsii ensimmäisen linkin 'Erotuomari'-otsikon jälkeen (oma nimi)."""
    k = BeautifulSoup(html, "html.parser")
    for el in k.find_all(string=re.compile(r"^\s*Erotuomari\s*$")):
        a = el.find_next("a", href=True)
        if a:
            return a
    return None


def etsi_linkki(html: str, teksti: str):
    """Etsii linkin, jonka teksti on täsmälleen annettu (isoilla/pienillä kirjaimilla ei väliä)."""
    k = BeautifulSoup(html, "html.parser")
    for a in k.find_all("a", href=True):
        if a.get_text(" ", strip=True).lower() == teksti.lower():
            return a
    return None


def kuvaile(nimi: str, r):
    k = BeautifulSoup(r.text, "html.parser")
    print(f"{nimi} -> {r.status_code} | otsikko: {sivun_otsikko(r.text)} | polku: "
          f"{urlparse(r.url).path[:50]} | rivejä: {len(k.find_all('tr'))} | valintaruutuja: "
          f"{len(k.find_all('input', {'type': 'checkbox'}))}")


def tulosta_linkit(html: str):
    """Tulostaa vain pelien hakuun viittaavat linkit (teksti + polku), ei henkilötietoja."""
    k = BeautifulSoup(html, "html.parser")
    sanat = ("avoin", "peli", "ottelu", "vapaa", "tarjol")
    linkit = []
    for a in k.find_all("a", href=True):
        teksti = a.get_text(" ", strip=True)
        if teksti and any(x in teksti.lower() for x in sanat):
            rivi = f"{teksti[:30]} -> {urlparse(a['href']).path[:50]}"
            if rivi not in linkit:
                linkit.append(rivi)
    print("Sivun linkit:", " ;; ".join(linkit[:15]) or "(ei osuvia)")


def kirjaudu(s: requests.Session) -> str:
    """Kokeilee ensin pelisivua, sitten sivuston etusivua. Kirjautuu, jos lomake löytyy."""
    u = urlparse(TASO_URL)
    juuri = f"{u.scheme}://{u.netloc}/"
    for osoite in (TASO_URL, juuri):
        r = s.get(osoite, timeout=30)
        nimi = "pelisivu" if osoite == TASO_URL else "etusivu"
        print(f"Haku ({nimi}) -> {r.status_code} | palvelin: {r.headers.get('Server', '?')} "
              f"| otsikko: {sivun_otsikko(r.text)}")
        if r.status_code != 200:
            continue
        lomake = etsi_lomake(r.text)
        if lomake is None:
            if osoite == TASO_URL:
                return r.text  # ei kirjautumislomaketta -> ollaan jo sisällä
            print("Etusivulla ei ole kirjautumislomaketta.")
            continue
        laheta_lomake(s, lomake, r.url)
        r2 = s.get(TASO_URL, timeout=30)
        kuvaile("Pelisivu kirjautumisen jälkeen", r2)
        r2.raise_for_status()

        # Kirjautumisen jälkeen Taso voi näyttää "Oma tili" -sivun. Erotuomarirooli
        # valitaan klikkaamalla omaa nimeä "Erotuomari"-laatikossa.
        if not onko_pelilista(r2.text):
            linkki = etsi_erotuomarilinkki(r2.text)
            if linkki is None:
                print("Erotuomari-linkkiä ei löytynyt Oma tili -sivulta.")
                tulosta_linkit(r2.text)
            else:
                print("Erotuomari-linkki löytyi, polku:", urlparse(linkki["href"]).path[:50])
                r3 = s.get(urljoin(r2.url, linkki["href"]), timeout=30)
                kuvaile("Erotuomarisivu", r3)
                r3.raise_for_status()
                # Valikon "Avoimet"-linkki vie avoimien pelien listalle
                avoimet = etsi_linkki(r3.text, "Avoimet")
                if avoimet is not None:
                    print("Avoimet-linkki löytyi, polku:", urlparse(avoimet["href"]).path[:50])
                    r2 = s.get(urljoin(r3.url, avoimet["href"]), timeout=30)
                else:
                    print("Avoimet-linkkiä ei löytynyt, kokeillaan TASO_URL:ia.")
                    tulosta_linkit(r3.text)
                    r2 = s.get(TASO_URL, timeout=30)
                kuvaile("Avoimet-sivu", r2)
                r2.raise_for_status()
                if not onko_pelilista(r2.text):
                    tulosta_linkit(r2.text)
        return r2.text
    raise requests.HTTPError("Pelisivua ei saatu auki eikä kirjautumislomaketta löytynyt")


def hae_pelit(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    pelit = {}
    paiva = ""
    for tr in soup.find_all("tr"):
        teksti = tr.get_text(" ", strip=True)
        on_peli = tr.find("input", {"type": "checkbox"}) is not None
        m = PAIVA_RE.search(teksti)
        if m and not on_peli:
            paiva = m.group(0)
            continue
        linkki = tr.find("a")
        if not on_peli or not linkki:
            continue
        numero = linkki.get_text(strip=True)
        kuvaus = " | ".join(
            x for x in (td.get_text(" ", strip=True) for td in tr.find_all("td")) if x
        )
        if SUODATIN and not any(w.lower() in kuvaus.lower() for w in SUODATIN):
            continue
        pelit[f"{paiva}#{numero}"] = f"{paiva}  {kuvaus}"
    return pelit


def main():
    TILA.parent.mkdir(exist_ok=True)
    tila = json.loads(TILA.read_text(encoding="utf-8")) if TILA.exists() else None

    s = requests.Session()
    s.headers.update({
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "fi-FI,fi;q=0.9,en;q=0.5",
    })

    try:
        html = kirjaudu(s)
        pelit = hae_pelit(html)
    except requests.RequestException as e:
        print("Verkkovirhe:", type(e).__name__, str(e)[:80] if not e.response else "")
        sys.exit(1)

    print(f"Löytyi {len(pelit)} peliä")  # vain määrä, ei sisältöä

    if TESTI:
        ilmoita("Taso-ilmoitin testi", f"Toimii. Löysin Tasosta {len(pelit)} peliä.")

    if not pelit:
        # Kirjautuminen epäonnistui tai sivun rakenne ei täsmää. Varoitetaan vain kerran.
        if not (tila and tila.get("varoitettu")):
            ilmoita("Taso-ilmoitin", "Pelejä ei löytynyt. Kirjautuminen tai sivun luku ei toimi.")
            TILA.write_text(
                json.dumps({"pelit": (tila or {}).get("pelit", {}), "varoitettu": True},
                           ensure_ascii=False),
                encoding="utf-8",
            )
        return

    if tila is None:
        TILA.write_text(json.dumps({"pelit": pelit, "varoitettu": False}, ensure_ascii=False),
                        encoding="utf-8")
        print("Ensimmäinen ajo: nykyiset pelit tallennettu.")
        return

    nahdyt = tila.get("pelit", {})
    uudet = {k: v for k, v in pelit.items() if k not in nahdyt}
    for v in uudet.values():
        ilmoita("Uusi peli Tasossa", v)
    print(f"Uusia pelejä: {len(uudet)}")

    nahdyt.update(pelit)
    TILA.write_text(json.dumps({"pelit": nahdyt, "varoitettu": False}, ensure_ascii=False),
                    encoding="utf-8")


if __name__ == "__main__":
    main()
