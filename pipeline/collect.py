#!/usr/bin/env python3
"""
World News Map — news collector.

Runs on GitHub Actions (full internet access). Pulls articles from:
  1. GDELT GKG 2.1 (English + machine-translated streams): ~100k outlets, 65 languages,
     each article already carries geocoded locations and a rich theme taxonomy.
  2. Google News RSS: ~50 national editions x 8 sections, plus local "geo" feeds for
     ~150 big cities.
  3. Curated RSS from major international outlets (gives real snippets).

Every article is placed where its SUBJECT happens (not where the outlet is based),
classified into one of 11 themes, de-duplicated, merged with the previous run
(rolling 24 h window) and written to out/articles.json.

Standard library only.
"""

import csv
import gzip
import html
import io
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.request
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache")
OUT = os.environ.get("WNM_OUT", os.path.join(os.path.dirname(HERE), "out"))
PREV = os.environ.get("WNM_PREV", "")          # previous articles.json (rolling window)
PREV_DAYS = os.environ.get("WNM_PREV_DAYS", "")  # previous days/ folder (daily archive)
KEEP_DAYS = int(os.environ.get("WNM_KEEP_DAYS", "14"))
DAY_MAX = int(os.environ.get("WNM_DAY_MAX", "25000"))
WINDOW_H = int(os.environ.get("WNM_WINDOW_H", "24"))
GKG_FILES = int(os.environ.get("WNM_GKG_FILES", "8"))   # 8 x 15 min = last 2 h
GKG_BACKFILL = os.environ.get("WNM_GKG_BACKFILL", "") == "1"
MAX_TOTAL = int(os.environ.get("WNM_MAX", "400000"))      # everything of the last 24 h (tiles)
WEEK_DAYS = int(os.environ.get("WNM_WEEK_DAYS", "7"))       # how far back the map can go
WEEK_DAY_MAX = int(os.environ.get("WNM_WEEK_DAY_MAX", "30000"))  # per older day (tiles7)
WEEK_BACKFILL = os.environ.get("WNM_WEEK_BACKFILL", "") == "1"
LOCAL_PER_COUNTRY = int(os.environ.get("WNM_LOCAL_CITIES", "14"))
OVERVIEW_MAX = int(os.environ.get("WNM_OVERVIEW", "25000"))  # what the world view loads first
TILE_MAX = int(os.environ.get("WNM_TILE_MAX", "4000"))       # articles per tile, at most
UA = "Mozilla/5.0 (compatible; WorldNewsMap/2.0; +https://github.com/Thomitoka/Worldnewsmap)"

csv.field_size_limit(sys.maxsize)
NOW = datetime.now(timezone.utc)
STATS = {"sources": {}, "categories": {}, "precision": {}, "gdelt_place": {}, "local": {}, "errors": []}


def log(*a):
    print(*a, flush=True)


def bump(group, key, n=1):
    STATS[group][key] = STATS[group].get(key, 0) + n


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def fetch(url, timeout=25, retries=2, binary=False):
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                return data if binary else data.decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise last


def fetch_many(urls, fn, workers=8):
    """Apply fn(url) in parallel, swallowing per-item failures."""
    def safe(u):
        try:
            return fn(u)
        except Exception as e:  # noqa: BLE001
            STATS["errors"].append(f"{u[:90]} -> {type(e).__name__}")
            return None
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(safe, urls))


# --------------------------------------------------------------------------- #
# Themes
# --------------------------------------------------------------------------- #
CATEGORIES = ["conflict", "politics", "economy", "environment", "disaster",
              "health", "tech", "society", "culture", "sport", "general"]

# Keyword rules. Latin-script entries are word-prefix regexes; CJK entries are substrings.
KW = {
 "conflict": r"""war|wars|warfare|strikes?|struck|drones?|killed|kills?|attacks?|attacked|shelled|downed|frontlines?|military|army|armies|troops?|soldiers?|missiles?|airstrikes?|air strikes?|drone strikes?|shelling|bombing|bombard\w*|artillery|front ?line|offensive|invasion|invad\w*|ceasefire|truce|militants?|insurgen\w*|rebels?|jihadis\w*|terror\w*|hostages?|gunmen|clashes|armed|weapons?|nato|idf|hamas|hezbollah|houthis?|isis|taliban|guerre|armée|militaires?|soldats?|frappes?|bombardements?|attentats?|otages?|cessez-le-feu|combats?|guerra|ejército|militar\w*|bombardeo\w*|misil\w*|alto el fuego|krieg\w*|armee|angriff\w*|raketen?|soldaten|waffenruhe|esercito|attacc\w*|conflito|войн\w*|війн\w*|арми\w*|армі\w*|ракет\w*|обстріл\w*|обстрел\w*|атак\w*|вибух\w*|взрыв\w*|дрон\w*|حرب|قصف|غارة|صاروخ|هجوم|جيش|savaş|saldırı|wojn\w*|wojsk\w*""",
 "politics": r"""mayors?|maire|alcalde\w*|bürgermeister\w*|sindaco|prefeito|мэр\w*|мер\w*|governor|gouverneur|elections?|elected|voters?|voting|ballots?|parliament\w*|congress\w*|senate|senators?|lawmakers?|legislat\w*|president\w*|prime minister|premier|ministers?|ministry|government\w*|cabinet|opposition|coalition|campaign\w*|referendum|diplomat\w*|summit|sanctions?|treaty|white house|kremlin|downing street|élections?|électora\w*|scrutin|députés?|sénat\w*|assemblée nationale|gouvernement\w*|ministres?|présiden\w*|premier ministre|elecci\w*|votación|gobierno|ministr[oa]s?|parlamento|congreso|wahl\w*|regierung\w*|bundestag|kanzler\w*|präsident\w*|governo|eleiç\w*|выбор\w*|вибор\w*|президент\w*|правительств\w*|уряд\w*|депутат\w*|парламент\w*|міністр\w*|министр\w*|кремл\w*|انتخابات|رئيس|حكومة|برلمان|وزير|seçim\w*|cumhurbaşkan\w*|hükümet\w*|wybor\w*|rząd\w*""",
 "economy": r"""prices?|retail\w*|black friday|cyber monday|small business\w*|shoppers?|shopping|consumers?|companies|ceo|markets?|real estate|housing market|automakers?|car sales|airlines?|manufactur\w*|investment\w*|deals?|econom\w*|gdp|inflation|interest rates?|central bank|federal reserve|the fed|ecb|stocks?|stock market|wall street|shares|investors?|earnings|profits?|revenue|tariffs?|exports?|imports?|recession|unemployment|layoffs?|jobs report|banks?|banking|oil prices?|crude|currenc\w*|bitcoin|crypto\w*|ipo|mergers?|acquisitions?|startups?|économi\w*|croissance|chômage|bourse|entreprises?|banques?|salaires?|pib|economía|mercados?|empresas?|bancos?|precios|wirtschaft\w*|börse\w*|unternehmen|zinsen|economia|borsa|aziend\w*|экономик\w*|економік\w*|рубл\w*|гривн\w*|нефт\w*|банк\w*|اقتصاد|أسعار|نفط|ekonomi\w*|enflasyon|gospodar\w*""",
 "environment": r"""climate|global warming|emissions?|carbon|co2|net zero|renewables?|solar power|wind power|wind farms?|pollution|air quality|biodiversity|deforestation|wildlife|endangered|species|glaciers?|cop ?\d\d|environment\w*|climat\w*|réchauffement|environnement\w*|biodiversité|énergies? renouvelables?|clima|medio ambiente|contaminación|klima\w*|umwelt\w*|erderwärmung|ambiente|inquinamento|климат\w*|клімат\w*|экологи\w*|екологі\w*|المناخ|البيئة|iklim|klimat\w*""",
 "disaster": r"""earthquakes?|quake|tsunami|floods?|flooding|flash floods?|hurricanes?|typhoons?|cyclones?|tornado\w*|wildfires?|bushfires?|blaze|landslides?|avalanche|volcan\w*|eruption|droughts?|heatwaves?|heat wave|plane crash|train crash|derail\w*|collapsed?|death toll|rescuers?|evacuat\w*|séismes?|tremblement de terre|inondations?|ouragans?|tempêtes?|incendies?|feux de forêt|glissement de terrain|effondrement|sismo|terremoto|inundaci\w*|huracán|incendios?|accidente|erdbeben|überschwemmung\w*|hochwasser|unwetter|alluvion\w*|землетрясени\w*|землетрус\w*|наводнени\w*|повін\w*|пожар\w*|пожеж\w*|زلزال|فيضان\w*|حريق|إعصار|deprem|yangın|powódź""",
 "health": r"""health\w*|hospitals?|doctors?|nurses?|patients?|diseases?|virus\w*|outbreaks?|epidemic|pandemic|covid\w*|flu|influenza|measles|cholera|ebola|mpox|dengue|cancer|vaccin\w*|medical|medicine|mental health|santé|hôpita\w*|médecins?|maladies?|épidémie|salud|médicos?|enfermedad\w*|vacuna\w*|gesundheit\w*|krankenhaus\w*|ärzte|krankheit\w*|impf\w*|salute|ospedal\w*|malattia|здоров\w*|больниц\w*|лікарн\w*|вирус\w*|вакцин\w*|صحة|مستشفى|وباء|لقاح|sağlık|hastane|zdrowi\w*""",
 "tech": r"""apps?|google|apple|microsoft|amazon|samsung|gadgets?|laptops?|printers?|broadband|5g|telecom\w*|internet|electric vehicles?|evs?|tech|technology|technologies|artificial intelligence|openai|chatgpt|nvidia|semiconductors?|chips?|smartphones?|iphone|software|cyber\w*|hackers?|hacked|data breach|robots?|robotics|spacex|nasa|rockets?|satellites?|astronauts?|telescope|moon|mars|space station|scientists?|researchers?|study finds|quantum|intelligence artificielle|numérique|technologi\w*|scientifiques?|fusée|inteligencia artificial|tecnolog\w*|ciencia|científic\w*|künstliche intelligenz|forscher\w*|wissenschaft\w*|scienza|искусственн\w*|технолог\w*|науч\w*|космо\w*|ذكاء اصطناعي|تكنولوجيا|yapay zeka|teknoloji""",
 "society": r"""obituar\w*|funerals?|dies at|passes away|community|residents?|neighbou?rhoods?|charity|volunteers?|families|toy drive|transport\w*|tram\w*|métro|subway|commuters?|traffic|airport|aéroport|aeropuerto|flughafen|protests?|protesters?|demonstrat\w*|police|arrest\w*|courts?|trial|judge|jail\w*|prison\w*|sentenced|murder\w*|crime\w*|shooting|stabbing|fraud|migrants?|migration|refugees?|asylum|immigra\w*|education|schools?|universit\w*|students?|teachers?|housing|poverty|human rights|women|lgbt\w*|abortion|racism|church|pope|manifestations?|grèves?|procès|tribunal|justice|condamné\w*|meurtre|réfugiés?|écoles?|élèves|enseignants?|logement|protesta\w*|policía|juicio|detenid\w*|asesinat\w*|migrantes|escuelas?|polizei|gericht\w*|prozess|festgenommen|mord\w*|flüchtling\w*|schulen?|polizia|processo|arrestat\w*|scuola|полици\w*|поліці\w*|суд\w*|задержан\w*|мигрант\w*|школ\w*|протест\w*|شرطة|محكمة|احتجاج\w*|لاجئ\w*|مدرسة|polis|mahkeme|protesto|policj\w*|sąd\w*""",
 "culture": r"""shows?|tours?|comedian\w*|tv|radio|podcasts?|royals?|christmas|thanksgiving|holidays?|halloween|recipes?|restaurants?|chefs?|food|travel|hotels?|lifestyle|entertainment|theat(?:re|er)|broadway|weddings?|hollywood|stars?|noël|vacances|films?|movies?|cinema|box office|oscars?|grammys?|festival|music|albums?|songs?|singer|rapper|concerts?|actor|actress|celebrit\w*|tv series|netflix|hbo|disney|novel|books?|authors?|artists?|museums?|exhibition|fashion|video games?|gaming|nintendo|playstation|xbox|anime|cinéma|chanteu\w*|acteur|actrice|séries?|livres?|expositions?|musées?|película|cine|cantante|actriz|libro|museo|kino|sänger\w*|schauspieler\w*|ausstellung|attore|attrice|фильм\w*|фільм\w*|кино\w*|кіно\w*|певиц\w*|певец|співа\w*|актер\w*|актор\w*|концерт\w*|فيلم|مهرجان|فنان|مسلسل|dizi|şarkıcı""",
 "sport": r"""copa|sudamericana|libertadores|olympiasieger\w*|quarterback|pitcher|touchdown|innings|nascar|hockey|baseball|basketball|softball|volleyball|wrestling|athletics|stadium|season|wins?|defeat\w*|scores|scored|goals?|derby|derbi|clásico|clasico|vs\.?|\d{1,2}[-–]\d{1,2}|beat|beats|clinch\w*|football|soccer|premier league|champions league|europa league|la liga|serie a|bundesliga|ligue 1|nba|nfl|mlb|nhl|tennis|golf|cricket|rugby|olymp\w*|world cup|grand prix|formula (1|one)|f1|motogp|cycling|tour de france|marathon|boxing|ufc|mma|athletes?|coach|striker|goalkeeper|midfielder|transfer window|championship|tournament|playoffs?|semi-?finals?|quarter-?finals?|fifa|uefa|ligue des champions|coupe du monde|entraîneur|joueurs?|buteur|mercato|fútbol|partido|entrenador|jugador\w*|goles|fußball\w*|trainer|spieler\w*|calcio|partita|allenatore|giocator\w*|futebol|técnico|футбол\w*|матч\w*|тренер\w*|сборн\w*|збірн\w*|чемпіонат\w*|чемпионат\w*|كرة القدم|مباراة|الدوري|منتخب|futbol|maç|piłk\w*|mecz\w*""",
}
CJK = {
 "conflict": "战争 军队 导弹 袭击 空袭 戦争 攻撃 ミサイル 軍事 전쟁 미사일 공격 군사",
 "politics": "选举 总统 政府 国会 首相 選挙 政権 大統領 대통령 선거 정부 국회",
 "economy": "经济 股市 通胀 关税 経済 株価 円安 景気 경제 증시 금리 환율",
 "environment": "气候 环境 污染 気候 環境 温暖化 기후 환경",
 "disaster": "地震 洪水 台风 火灾 事故 台風 豪雨 火災 지진 태풍 화재 홍수",
 "health": "医院 疫情 病毒 疫苗 病院 ワクチン 感染 병원 백신 감염",
 "tech": "人工智能 科技 芯片 航天 人工知能 半導体 宇宙 인공지능 반도체 과학",
 "society": "警方 法院 抗议 学校 警察 裁判 逮捕 학교 경찰 법원 시위",
 "culture": "电影 明星 歌手 演唱会 映画 アニメ 영화 가수 드라마 콘서트",
 "sport": "足球 比赛 联赛 球员 サッカー 野球 試合 優勝 축구 야구 경기 우승",
}

# Extra multilingual keywords (es/pt/de/it/nl/pl/ro/sv/no/da/tr/id/vi), appended to KW
KW_EXTRA = {
 "conflict": r"ataque\w*|ataca\w*|guerra|ejército|exército|misil\w*|bombarde\w*|krieg\w*|angriff\w*|armee|soldat\w*|esercito|attacco|oorlog|aanval\w*|wojsk\w*|wojn\w*|atak\w*|război|armat\w*|krig\w*|anfall|saldırı|savaş|serangan|perang|tấn công|chiến tranh|quân đội|공습|폭격",
 "politics": r"gobierno|presidente|elecciones|diputad\w*|senado|congreso|partido|psoe|governo|eleições|deputad\w*|regierung|kanzler\w*|wahl\w*|bundestag|partei|linke|afd|cdu|spd|governo|elezion\w*|parlamento|regering\w*|verkiezing\w*|minister\w*|rząd\w*|wybor\w*|sejm\w*|prezydent\w*|guvern\w*|premier\w*|alegeri|președint\w*|preşedint\w*|parlament\w*|valet|riksdag\w*|statsminister\w*|stortinget|seçim\w*|cumhurbaşkan\w*|pemerintah|pemilu|presiden|chính phủ|bầu cử|quốc hội|thủ tướng|대통령|국회|여당|야당|민주당|국민의힘|정부|ambassad\w*|embajad\w*|democrat\w*|republican\w*|budget\w*|presupuesto|orçamento|haushalt|bilancio|buget\w*|councils?|municip\w*|gemeente|kommun\w*",
 "economy": r"precio\w*|preço\w*|empleo|salario\w*|petroler\w*|nafta|combustible\w*|subasta|vendas|mercado|preis\w*|inflazione|prezz\w*|prijs\w*|economie|ceny|gospodarc\w*|prețul|prețuri|dollar\w*|aktie\w*|kronor|ekonomi\w*|fiyat\w*|harga|ekonomi|kinh tế|xuất khẩu|관세|수출|금값|부동산|주가|employers?|hiring|tax\w*|impuesto\w*|imposto\w*|steuer\w*|tasse|containers?|contenedores|shipping",
 "disaster": r"incendio\w*|terremoto|inundaci\w*|explosi\w*|explos\w*|unwetter|überschwemmung\w*|alluvione|esplosione|ontploffing|wybuch\w*|pożar\w*|incendiu|explozie|cháy|động đất|폭발|화재|사고|accident\w*|acidente\w*|unfall\w*|incidente|wypad\w*|tai nạn|neige|verglas|snow|storm\w*|tempête|sequía|dürre",
 "health": r"salud|saúde|hospital\w*|médic\w*|krank\w*|klinik\w*|ospedale|ziekenhuis|szpital\w*|zdrow\w*|spital\w*|sănătate|sjukhus\w*|sykehus\w*|sağlık|kesehatan|rumah sakit|sức khỏe|bác sĩ|건강|의료|병원|สุขภาพ|โรงพยาบาล|หมอ",
 "society": r"policía|polícia|polizei|polizia|politie|policj\w*|poliți\w*|polis\w*|polisi|công an|cảnh sát|경찰|검찰|체포|tribunal|juez|juiz|gericht\w*|tribunale|rechtbank|sąd\w*|instanț\w*|domstol\w*|mahkeme|pengadilan|tòa án|detenid\w*|preso\w*|festgenommen|arrestat\w*|aresztowan\w*|arestat\w*|gripen|tráfico|trânsito|tránsito|verkehr|traffico|verkeer|trafic|trafik|giao thông|교통|escuela\w*|escola\w*|schule\w*|scuola|szkoł\w*|școal\w*|skol\w*|okul\w*|sekolah|trường|학교|antisemit\w*|racis\w*|rassis\w*|wyklucz\w*|społeczn\w*|sozial\w*|sociale|delit\w*|crim\w*|estacionamiento|parking|parkering|vivienda|moradia|wohnung\w*|priests?|church\w*|iglesia|kirche|chiesa|kościoł\w*|biserica|kyrka|kirke|religi\w*|faith",
 "culture": r"música|cantor\w*|filme\w*|película\w*|teatro|museu|libro\w*|livro\w*|musik\w*|konzert\w*|theater|museum\w*|film\w*|muzyk\w*|koncert\w*|muzeum|muzică|concert\w*|muzeu|böcker|festival\w*|navidad|weihnacht\w*|natale|kerst\w*|święt\w*|crăciun|noel|lễ hội|âm nhạc|phim|영화|가수|공연|드라마|gyűjtemény|kiállítás|zene|koncert",
 "sport": r"fútbol|futebol|fußball|calcio|voetbal|piłka|fotbal|fotboll|fotball|futbol|sepak bola|bóng đá|축구|야구|liga|gol\w*|entrenador|treinador|allenatore|selección|seleção|campeonato|turnier|torneo|toernooi|mecz|meci|maç|pertandingan|경기|선수|esqui|biathlon",
 "tech": r"tecnolog\w*|technolog\w*|tecnologi\w*|technologi\w*|technologie|teknologi\w*|công nghệ|기술|인공지능|bizum|internet|aplicación|aplicativo|digital\w*|cyfrow\w*|digitaliz\w*|smartphone\w*|startup\w*",
 "environment": r"clima\w*|medio ambiente|meio ambiente|umwelt\w*|ambiente|klimat\w*|środowisk\w*|miljø\w*|miljö\w*|iklim|lingkungan|môi trường|khí hậu|기후|환경|animales|wildlife|fauna|forest\w*|bosque\w*|floresta\w*|wald|beach\w*|playa\w*|praia\w*",
}
KW_EXTRA["society"] += r"|polizei\w*|convicted|charges|lawyers?|inquest|abogad\w*|anwalt\w*|avvocat\w*|advocaat|crimin\w*|murió|morreu|muere|homicid\w*|asesin\w*|habitants|population|démograph\w*|demograf\w*"
KW_EXTRA["economy"] += r"|ventas|venda\w*|verkauf\w*|vendite|contracts?|contrat\w*|contrato\w*|vertrag\w*|crecimiento|crescimento|wachstum|proyectos|projets?|biotech\w*|industr\w*"
KW_EXTRA["health"] += r"|sarampión|sarampo|masern|morbillo|rougeole|casos|cases|jantung|stroke|đột quỵ|corazón|herz\w*"
KW_EXTRA["environment"] += r"|naperőmű\w*|solar\w*|énergie\w*|energía|energia|energie\w*"
KW_EXTRA["conflict"] += r"|військов\w*|военн\w*|війн\w*|войн\w*|arsenal|pistol\w*|armas?|waffen"
for _c, _p in KW_EXTRA.items():
    KW[_c] = KW[_c] + "|" + "|".join(w for w in _p.split("|") if w)

KW_RE = {c: re.compile(r"(?<!\w)(?:" + p.replace("\n", "") + r")(?!\w)", re.I) for c, p in KW.items()}
CJK_EXTRA = {
 "conflict": "공습 폭격 미사일 전쟁 군 ทหาร สงคราม",
 "politics": "대통령 국회 여당 야당 민주당 국민의힘 정부 장관 총리 รัฐบาล นายก เลือกตั้ง",
 "economy": "관세 수출 금값 부동산 주가 경제 금리 기업 เศรษฐกิจ ราคา",
 "disaster": "폭발 화재 사고 지진 태풍 ไฟไหม้ น้ำท่วม",
 "health": "건강 의료 병원 สุขภาพ โรงพยาบาล หมอ",
 "society": "경찰 검찰 체포 교통 학교 법원 ตำรวจ",
 "culture": "영화 가수 공연 드라마",
 "sport": "축구 야구 경기 선수 ฟุตบอล",
 "tech": "기술 인공지능 반도체",
 "environment": "기후 환경",
}
for _c, _w in CJK_EXTRA.items():
    CJK[_c] = CJK[_c] + " " + _w
CJK_LIST = {c: s.split() for c, s in CJK.items()}

# Google News section -> prior
SECTION_PRIOR = {"BUSINESS": "economy", "TECHNOLOGY": "tech", "ENTERTAINMENT": "culture",
                 "SPORTS": "sport", "SCIENCE": "tech", "HEALTH": "health"}

# GDELT GKG theme prefixes -> (category, weight)
GKG_RULES = [
    ("ARMEDCONFLICT", "conflict", 3), ("MILITARY", "conflict", 2), ("TERROR", "conflict", 3),
    ("WB_2433_CONFLICT_AND_VIOLENCE", "conflict", 2), ("REBELLION", "conflict", 2),
    ("INSURGENCY", "conflict", 2), ("CEASEFIRE", "conflict", 3), ("PEACEKEEPING", "conflict", 2),
    ("WMD", "conflict", 2), ("SUICIDE_ATTACK", "conflict", 3), ("SEIGE", "conflict", 2),
    ("TAX_WEAPONS", "conflict", 2), ("KILL", "conflict", 1),
    ("ELECTION", "politics", 3), ("LEGISLATION", "politics", 2), ("DEMOCRACY", "politics", 2),
    ("TAX_POLITICAL_PARTY", "politics", 2), ("USPEC_POLITICS", "politics", 2),
    ("SANCTIONS", "politics", 2), ("IMPEACHMENT", "politics", 3), ("VETO", "politics", 2),
    ("CONSTITUTIONAL", "politics", 2), ("GENERAL_GOVERNMENT", "politics", 1), ("LEADER", "politics", 1),
    ("ECON_", "economy", 2), ("EPU_ECONOMY", "economy", 1), ("WB_1235_CENTRAL_BANKS", "economy", 2),
    ("TAX_ECON_PRICE", "economy", 2), ("UNEMPLOYMENT", "economy", 2), ("WB_698_TRADE", "economy", 2),
    ("ENV_", "environment", 2), ("WB_567_CLIMATE_CHANGE", "environment", 3),
    ("UNGP_CLIMATE_CHANGE_ACTION", "environment", 3), ("WB_1777_FORESTS", "environment", 2),
    ("NATURAL_DISASTER", "disaster", 3), ("MANMADE_DISASTER", "disaster", 3), ("EVACUATION", "disaster", 2),
    ("HEALTH_", "health", 2), ("MEDICAL", "health", 2), ("TAX_DISEASE", "health", 2),
    ("EPIDEMIC", "health", 3), ("WB_621_HEALTH", "health", 2), ("GENERAL_HEALTH", "health", 2),
    ("CYBER_ATTACK", "tech", 3), ("SCIENCE", "tech", 2), ("TAX_FNCACT_SCIENTIST", "tech", 1),
    ("WB_133_INFORMATION_AND_COMMUNICATION_TECHNOLOGIES", "tech", 1),
    ("PROTEST", "society", 3), ("UNREST_", "society", 2), ("CRIME_", "society", 2), ("ARREST", "society", 2),
    ("TRIAL", "society", 2), ("SOC_GENERALCRIME", "society", 2), ("IMMIGRATION", "society", 2),
    ("REFUGEES", "society", 2), ("HUMAN_RIGHTS", "society", 2), ("EDUCATION", "society", 2),
    ("KIDNAP", "society", 2), ("DRUG_TRADE", "society", 2), ("LGBT", "society", 2),
    ("DISCRIMINATION", "society", 2), ("TAX_FNCACT_POLICE", "society", 1),
    ("TAX_FNCACT_ACTOR", "culture", 2), ("TAX_FNCACT_ACTRESS", "culture", 2),
    ("TAX_FNCACT_SINGER", "culture", 2), ("TAX_FNCACT_MUSICIAN", "culture", 2), ("TAX_FNCACT_ARTIST", "culture", 1),
    ("TAX_FNCACT_ATHLETE", "sport", 2), ("SOC_POINTSOFINTEREST_STADIUM", "sport", 2),
    ("WB_135_TRANSPORT", "society", 1), ("PUBLIC_TRANSPORT", "society", 2), ("WB_840_JUSTICE", "society", 2),
    ("WB_1014_CRIMINAL_JUSTICE", "society", 2), ("SECURITY_SERVICES", "society", 1),
    ("WB_832_ANTI_CORRUPTION", "politics", 2), ("CORRUPTION", "politics", 2), ("EPU_POLICY", "politics", 1),
    ("WB_2670_JOBS", "economy", 2), ("AGRICULTURE", "economy", 2), ("WB_696_PUBLIC_SECTOR", "politics", 1),
    ("GEN_HOLIDAY", "culture", 1), ("MEDIA_", "culture", 1), ("WB_694_BROADCAST", "culture", 1),
    ("WB_662_SOCIAL_MEDIA", "tech", 1), ("WB_652_ICT", "tech", 2), ("UNGP_FORESTS", "environment", 1),
    ("CRISISLEX_T03_DEAD", "disaster", 1), ("TAX_WORLDMAMMALS", "environment", 1), ("TAX_FNCACT_FOOTBALLER", "sport", 3), ("TAX_FNCACT_COACH", "sport", 2),
]
PRIORITY = {c: i for i, c in enumerate(["conflict", "disaster", "sport", "health", "environment",
                                         "tech", "culture", "economy", "society", "politics", "general"])}


def classify(title, snippet="", section=None, gkg_themes=None):
    scores = {}
    for c, rx in KW_RE.items():
        n = len(rx.findall(title))
        if snippet:
            n_s = len(rx.findall(snippet))
        else:
            n_s = 0
        if n or n_s:
            scores[c] = scores.get(c, 0) + 3 * n + n_s
    for c, words in CJK_LIST.items():
        for w in words:
            if w in title:
                scores[c] = scores.get(c, 0) + 3
    if LEADER_RE.search(title):
        scores["politics"] = scores.get("politics", 0) + 2.5
    if CLUB_RE.search(norm(title)):
        scores["sport"] = scores.get("sport", 0) + 3
    if re.search(r"(?<![\w.])AI(?![\w.])", title):
        scores["tech"] = scores.get("tech", 0) + 3
    if section and section in SECTION_PRIOR:
        c = SECTION_PRIOR[section]
        scores[c] = scores.get(c, 0) + 3.5
    if gkg_themes:
        g = {}
        for t in gkg_themes:
            for pre, c, w in GKG_RULES:
                if t.startswith(pre):
                    g[c] = g.get(c, 0) + w
                    break
        for c, v in g.items():
            scores[c] = scores.get(c, 0) + min(v, 8) * 0.6
    if not scores:
        return "general"
    best = max(scores.items(), key=lambda kv: (kv[1], -PRIORITY[kv[0]]))
    return best[0] if best[1] >= 2 else "general"


# --------------------------------------------------------------------------- #
# Gazetteer & geocoding (place = SUBJECT of the article)
# --------------------------------------------------------------------------- #
def norm(s):
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return s.lower().replace("’", "'").strip()


LATIN = re.compile(r"[A-Za-zÀ-ɏ]")
CYR = re.compile(r"[Ѐ-ӿ]")
CJK_RX = re.compile(r"[぀-ヿ㐀-鿿가-힯]")
TOKEN = re.compile(r"[\w'’\-]+", re.U)

# City/country names that are also common words or first names: accepted only with
# supporting context (feed of the same country, or "in/à/en ... X").
RISKY = set("""
nice mobile reading split bath sale victoria lincoln jackson florence phoenix orlando austin
charlotte jordan hamilton columbus lafayette buffalo surprise mesa derby liberty chad
independence normal gary tyler kent lewis marion hope faith grace joy rich deal best union
essen halle hof mark worms weil wels gera bergen mainz dessau cottbus trier ulm turkey
""".split())
# Generic words that must never be read as places.
STOP = set("""toyota gold sandringham 
man of as la le les de van san santa st saint los las el al du des da do dos das the
york new university college central north south east west city state republic island islands
president prime minister police army news today live video breaking update report
march may june july august april january february december october november september
monday tuesday wednesday thursday friday saturday sunday
apple amazon meta google tesla nike shell total orange vodafone
trump biden obama putin musk macron
chelsea arsenal
""".split())
# Club / brand names that would be mis-geocoded (handled as phrases).
STOP_PHRASES = ["new york times", "washington post", "los angeles times",
                "boston globe", "times of india", "jerusalem post", "hindustan times",
                "south china morning post", "moscow times", "kyiv independent", "japan times"]

SHORT_ACRONYMS = {"us", "uk", "usa", "uae", "drc"}
PREPS = set("in at near from à au aux en dans près de del en a em na no im bei aus in nach в во у на из під под до".split())


class Gazetteer:
    def __init__(self):
        self.fips = {}
        self.local = {}
        self.big = {}
        self.index = {}          # norm key -> list of candidates
        self.cjk = []            # (key, cand) for scripts without spaces
        self.countries = {}      # ISO2 -> dict(name, lat, lon)

    def add(self, key, cand, force=False):
        if not force:
            if len(key) < 3 and not CJK_RX.search(key):
                return
            if key in STOP:
                return
        self.index.setdefault(key, []).append(cand)
        if CJK_RX.search(key) and len(key) >= 2 and cand["pop"] >= 300000:
            self.cjk.append((key, cand))

    def lookup(self, key):
        return self.index.get(key, [])


def load_gazetteer():
    os.makedirs(CACHE, exist_ok=True)
    base = "https://download.geonames.org/export/dump/"
    files = {"cities15000.zip": None, "cities500.zip": None, "countryInfo.txt": None, "admin1CodesASCII.txt": None}
    for f in files:
        p = os.path.join(CACHE, f)
        if not os.path.exists(p) or os.path.getsize(p) < 100:
            log("download", f)
            data = fetch(base + f, timeout=90, binary=True)
            with open(p + ".part", "wb") as fh:
                fh.write(data)
            os.replace(p + ".part", p)
        files[f] = p

    gz = Gazetteer()
    cities = []
    with zipfile.ZipFile(files["cities15000.zip"]) as z:
        with z.open("cities15000.txt") as fh:
            for line in io.TextIOWrapper(fh, "utf-8"):
                p = line.rstrip("\n").split("\t")
                if len(p) < 15:
                    continue
                try:
                    pop = int(p[14] or 0)
                    lat, lon = float(p[4]), float(p[5])
                except ValueError:
                    continue
                cities.append((p[1], p[2], p[3], lat, lon, p[8], p[10], pop))

    # countries: names in ~26 languages + population-weighted centroid
    cnames = json.load(open(os.path.join(HERE, "data", "country_names.json"), encoding="utf-8"))
    info = {}
    for line in open(files["countryInfo.txt"], encoding="utf-8"):
        if line.startswith("#"):
            continue
        p = line.rstrip("\n").split("\t")
        if len(p) > 5:
            info[p[0]] = p[4]
            if p[3]:
                gz.fips[p[3]] = p[0]
    acc = {}
    for name, ascii_, alts, lat, lon, cc, adm1, pop in cities:
        a = acc.setdefault(cc, [0.0, 0.0, 0])
        w = max(pop, 1)
        a[0] += lat * w; a[1] += lon * w; a[2] += w
    for cc, (sl, so, w) in acc.items():
        nm = DISPLAY.get(cc) or (cnames.get(cc) or [info.get(cc, cc)])[0]
        gz.countries[cc] = {"name": nm, "lat": sl / w, "lon": so / w}
        cand = {"level": 0, "name": nm, "cc": cc, "lat": sl / w, "lon": so / w, "pop": 10**9}
        for n in set((cnames.get(cc) or []) + [info.get(cc, "")]):
            if n and len(n) >= 3:
                gz.add(norm(n), cand, force=True)
    for k, cc in EXTRA_COUNTRY_KEYS.items():
        if cc in gz.countries:
            c = gz.countries[cc]
            gz.add(k, {"level": 0, "name": c["name"], "cc": cc, "lat": c["lat"], "lon": c["lon"], "pop": 10**9}, force=True)

    for lat, lon, cc, *names in REGIONS:
        cand = {"level": 1, "name": names[0], "cc": cc, "lat": lat, "lon": lon, "pop": 10**8, "famous": True}
        for n in names:
            gz.add(norm(n), cand, force=True)

    # admin-1 regions (centroid = population-weighted mean of their cities)
    adm_names = {}
    for line in open(files["admin1CodesASCII.txt"], encoding="utf-8"):
        p = line.rstrip("\n").split("\t")
        if len(p) >= 2:
            adm_names[p[0]] = p[1]
    aacc = {}
    for name, ascii_, alts, lat, lon, cc, adm1, pop in cities:
        a = aacc.setdefault(f"{cc}.{adm1}", [0.0, 0.0, 0])
        w = max(pop, 1)
        a[0] += lat * w; a[1] += lon * w; a[2] += w
    for code, (sl, so, w) in aacc.items():
        nm = adm_names.get(code)
        if not nm or len(nm) < 4:
            continue
        cc = code.split(".")[0]
        cand = {"level": 1, "name": nm, "cc": cc, "lat": sl / w, "lon": so / w, "pop": w}
        gz.add(norm(nm), cand)

    # cities with multilingual alternate names
    for name, ascii_, alts, lat, lon, cc, adm1, pop in cities:
        cand = {"level": 2, "name": name, "cc": cc, "lat": lat, "lon": lon, "pop": pop}
        keys = {norm(name), norm(ascii_)}
        if pop >= 50000:
            for a in alts.split(","):
                a = a.strip()
                if not a or any(ch.isdigit() for ch in a):
                    continue
                if a.isupper() and len(a) <= 4:        # airport / short codes
                    continue
                if a.islower() and LATIN.search(a):    # lowercase variants are noise
                    continue
                k = norm(a)
                # a foreign name of a city that is also a country's name ("Albania" for Albany, NY): the country wins
                if any(c["level"] == 0 for c in gz.index.get(k, ())):
                    continue
                keys.add(k)
        for k in keys:
            gz.add(k, cand)
    for name, ascii_, alts, lat, lon, cc, adm1, pop in cities:
        if pop >= 100000:
            gz.big.setdefault(cc, []).append((pop, name))
    for cc in gz.big:
        gz.big[cc].sort(reverse=True)
    # local places: towns (500+ people) and neighbourhoods (PPLX), used only to refine a place
    # already found nearby (see refine_local)
    with zipfile.ZipFile(files["cities500.zip"]) as z:
        with z.open("cities500.txt") as fh:
            for line in io.TextIOWrapper(fh, "utf-8"):
                p = line.rstrip("\n").split("\t")
                if len(p) < 15:
                    continue
                try:
                    pop = int(p[14] or 0)
                    lat, lon = float(p[4]), float(p[5])
                except ValueError:
                    continue
                code = p[7]
                if code not in ("PPLX", "PPL", "PPLA3", "PPLA4", "PPLA2") or (code != "PPLX" and pop >= 15000):
                    continue                     # bigger towns are already in the main index
                cand = {"level": 3, "name": p[1], "cc": p[8], "lat": lat, "lon": lon, "pop": pop, "nb": code == "PPLX"}
                for k in {norm(p[1]), norm(p[2])}:
                    if len(k) >= 4 and k not in STOP:
                        gz.local.setdefault(k, []).append(cand)
    log(f"gazetteer: {len(gz.index)} keys, {len(gz.countries)} countries, {len(gz.cjk)} cjk, {len(gz.local)} local names")
    return gz


LOCAL_STOP = set("""europa europe afrique africa asia asie america amerique oriente orient
centre center centro zentrum downtown midtown uptown north south east west nord sud est ouest norte sur
city ville stadt citta ciudad cidade market church station airport harbour harbor port beach park
union liberty victory freedom independence progress unity paradise eden hope providence
""".split())
PERSON_WORDS = set("""pm mp mr mrs ms dr sir lord lady dame mayor maire president presidente minister ministre
senator senateur governor gouverneur chancellor coach manager captain judge juge king queen prince princess
saint st minister's secretary premier ceo chef""".split())
SAY_WORDS = set("""says said tells told warns warned urges urged insists claims claimed admits announced announces
dit déclare affirme estime annonce sagt erklärt dice afirma dijo disse""".split())


def _km(a_lat, a_lon, b_lat, b_lon):
    r = math.pi / 180
    x = (b_lon - a_lon) * r * math.cos((a_lat + b_lat) * r / 2)
    y = (b_lat - a_lat) * r
    return 6371 * math.hypot(x, y)


def refine_local(title, place, gz):
    """A headline names a town or a neighbourhood close to the place already found
    ("Fire in Montmartre" placed in Paris) -> move the article there.
    Only proper nouns, only in the same country, only near the anchor, never an ambiguous name."""
    if not gz.local or place.get("level", 0) >= 3 or not place.get("cc"):
        return place
    lvl = place.get("level", 0)
    reach = {0: 2500, 1: 250, 2: 40}.get(lvl, 40)
    toks = tokens_with_pos(title)
    is_title_case = sum(1 for t, _ in toks if t[:1].isupper()) > 0.6 * max(len(toks), 1)
    best = None
    for i in range(len(toks)):
        for size in (3, 2, 1):
            if i + size > len(toks):
                continue
            words = [toks[j][0] for j in range(i, i + size)]
            if not all(w[:1].isupper() for w in words if LATIN.search(w)):
                continue
            key = norm(" ".join(words)).strip("'’-")
            if len(key) < 4 or key in STOP or key in LOCAL_STOP or key in gz.index or any(ch.isdigit() for ch in key):
                continue                          # a big city / country name: the main geocoder's job
            cands = [c for c in gz.local.get(key, []) if c["cc"] == place["cc"]]
            if not cands:
                continue
            near = [c for c in cands if _km(place["lat"], place["lon"], c["lat"], c["lon"]) <= reach]
            if len(near) != 1:
                continue                          # none close, or several places with that name
            c = near[0]
            prev = norm(toks[i - 1][0]) if i > 0 else ""
            nxt = norm(toks[i + size][0]) if i + size < len(toks) else ""
            prev_raw = toks[i - 1][0] if i > 0 else ""
            if prev in PERSON_WORDS or nxt in SAY_WORDS:
                continue                          # "PM Burnham", "Burnham says": a person
            if size == 1 and prev_raw[:1].isupper() and prev not in PREPS and not is_title_case:
                continue                          # "Andy Burnham": the end of a name
            after = title[toks[i][1] + len(words[0]):toks[i][1] + len(words[0]) + 2] if size == 1 else ""
            if size == 1 and prev not in PREPS and not re.match(r"\s*[:,–—-]", after):
                continue                          # a lone name with no "in"/"à" before it may be a person ("Burnham refuses…")
            if size == 1 and is_title_case and prev not in PREPS and lvl < 2:
                continue                          # One Word In A Title-Case Headline is too weak
            if lvl == 0 and c["pop"] < 2000 and prev not in PREPS:
                continue
            score = (size, c["nb"], c["pop"])
            if best is None or score > best[0]:
                best = (score, c)
    if not best:
        return place
    c = best[1]
    if place.get("name") and norm(place["name"]) == norm(c["name"]):
        return place
    out = dict(place)
    out.update({"level": 3, "name": c["name"], "lat": c["lat"], "lon": c["lon"],
                "area": place.get("name") if lvl >= 1 else None})
    return out


DISPLAY = {"CN": "China", "TR": "Turkey", "US": "United States", "GB": "United Kingdom", "RU": "Russia", "KR": "South Korea",
           "KP": "North Korea", "IR": "Iran", "SY": "Syria", "VE": "Venezuela", "VN": "Vietnam",
           "PS": "Palestine", "CD": "DR Congo", "CG": "Congo", "TW": "Taiwan", "CZ": "Czechia",
           "BO": "Bolivia", "TZ": "Tanzania", "LA": "Laos", "MD": "Moldova", "VA": "Vatican"}

# demonyms & short forms (all point to the country)
EXTRA_COUNTRY_KEYS = {
    "ukrainian": "UA", "ukrainien": "UA", "ukrainienne": "UA", "ucraniano": "UA", "ukrainische": "UA",
    "russian": "RU", "russe": "RU", "ruso": "RU", "russische": "RU", "russia's": "RU",
    "israeli": "IL", "israélien": "IL", "israelí": "IL", "israelische": "IL",
    "palestinian": "PS", "palestinien": "PS", "gaza": "PS", "west bank": "PS", "cisjordanie": "PS",
    "iranian": "IR", "iranien": "IR", "syrian": "SY", "syrien": "SY", "lebanese": "LB", "libanais": "LB",
    "chinese": "CN", "chinois": "CN", "beijing's": "CN", "american": "US", "américain": "US",
    "us": "US", "usa": "US", "uae": "AE", "drc": "CD", "états-unis": "US", "eeuu": "US", "british": "GB", "britannique": "GB",
    "uk": "GB", "french": "FR", "français": "FR", "german": "DE", "allemand": "DE", "japanese": "JP",
    "japonais": "JP", "korean": "KR", "north korean": "KP", "north korea": "KP", "corée du nord": "KP",
    "indian": "IN", "indien": "IN", "pakistani": "PK", "afghan": "AF", "turkish": "TR", "turc": "TR",
    "sudanese": "SD", "soudanais": "SD", "yemeni": "YE", "venezuelan": "VE", "mexican": "MX",
    "brazilian": "BR", "brésilien": "BR", "canadian": "CA", "australian": "AU", "nigerian": "NG",
    "south african": "ZA", "egyptian": "EG", "saudi": "SA", "taiwanese": "TW", "polish": "PL",
    "italian": "IT", "italien": "IT", "spanish": "ES", "espagnol": "ES", "argentine": "AR",
    "colombian": "CO", "haitian": "HT", "congolese": "CD", "ethiopian": "ET", "somali": "SO",
}


# Heads of state / government (fallback location = their country; also a politics signal)
LEADERS = {
    "trump": "US", "vance": "US", "rubio": "US", "трамп": "US", "ترامب": "US", "特朗普": "US",
    "putin": "RU", "poutine": "RU", "lavrov": "RU", "peskov": "RU", "путин": "RU", "путін": "RU", "بوتين": "RU",
    "zelensky": "UA", "zelenskyy": "UA", "zelenski": "UA", "selenskyj": "UA", "зеленский": "UA", "зеленський": "UA",
    "macron": "FR", "lecornu": "FR", "макрон": "FR", "starmer": "GB", "merz": "DE", "meloni": "IT",
    "sánchez": "ES", "netanyahu": "IL", "netanyahou": "IL", "нетаньяху": "IL", "erdogan": "TR", "erdoğan": "TR",
    "xi jinping": "CN", "习近平": "CN", "modi": "IN", "lula": "BR", "milei": "AR", "sheinbaum": "MX",
    "carney": "CA", "albanese": "AU", "takaichi": "JP", "lee jae-myung": "KR", "kim jong un": "KP",
    "khamenei": "IR", "pezeshkian": "IR", "mohammed bin salman": "SA", "sisi": "EG", "orbán": "HU", "orban": "HU",
    "tusk": "PL", "maduro": "VE", "ramaphosa": "ZA", "tinubu": "NG", "ruto": "KE", "prabowo": "ID",
    "marcos": "PH", "shehbaz": "PK", "al-sharaa": "SY", "lukashenko": "BY", "лукашенко": "BY",
    "aliyev": "AZ", "pashinyan": "AM", "von der leyen": "BE", "fico": "SK", "frederiksen": "DK",
}
LEADER_RE = re.compile(r"(?<!\w)(" + "|".join(sorted(map(re.escape, LEADERS), key=len, reverse=True)) + r")(?!\w)", re.I)
# Seats of power and famous places -> (city, country)
LANDMARKS = {
    "élysée": ("Paris", "FR"), "elysee": ("Paris", "FR"), "matignon": ("Paris", "FR"),
    "kremlin": ("Moscow", "RU"), "кремл": ("Moscow", "RU"), "white house": ("Washington", "US"),
    "maison blanche": ("Washington", "US"), "casa blanca": ("Washington", "US"), "weißen haus": ("Washington", "US"),
    "capitol hill": ("Washington", "US"), "pentagon": ("Washington", "US"), "federal reserve": ("Washington", "US"),
    "downing street": ("London", "GB"), "westminster": ("London", "GB"), "wall street": ("New York City", "US"),
    "silicon valley": ("San Jose", "US"), "hollywood": ("Los Angeles", "US"), "bollywood": ("Mumbai", "IN"),
    "vatican": ("Vatican City", "VA"), "vaticano": ("Vatican City", "VA"), "bundestag": ("Berlin", "DE"),
    "knesset": ("Jerusalem", "IL"), "zhongnanhai": ("Beijing", "CN"), "bruxelles": ("Brussels", "BE"),
    # sports clubs -> home city
    "psg": ("Paris", "FR"), "paris saint-germain": ("Paris", "FR"), "olympique de marseille": ("Marseille", "FR"),
    "olympique lyonnais": ("Lyon", "FR"), "real madrid": ("Madrid", "ES"), "atletico madrid": ("Madrid", "ES"),
    "atlético de madrid": ("Madrid", "ES"), "barça": ("Barcelona", "ES"), "fc barcelona": ("Barcelona", "ES"),
    "manchester united": ("Manchester", "GB"), "manchester city": ("Manchester", "GB"), "man utd": ("Manchester", "GB"),
    "chelsea": ("London", "GB"), "arsenal": ("London", "GB"), "tottenham": ("London", "GB"),
    "west ham": ("London", "GB"), "juventus": ("Turin", "IT"), "inter milan": ("Milan", "IT"), "ac milan": ("Milan", "IT"),
    "napoli": ("Naples", "IT"), "as roma": ("Rome", "IT"), "lazio": ("Rome", "IT"), "bayern munich": ("Munich", "DE"),
    "bayern münchen": ("Munich", "DE"), "borussia dortmund": ("Dortmund", "DE"), "ajax": ("Amsterdam", "NL"),
    "benfica": ("Lisbon", "PT"), "fc porto": ("Porto", "PT"), "galatasaray": ("Istanbul", "TR"), "fenerbahçe": ("Istanbul", "TR"),
    "flamengo": ("Rio de Janeiro", "BR"), "boca juniors": ("Buenos Aires", "AR"), "river plate": ("Buenos Aires", "AR"),
    "lakers": ("Los Angeles", "US"), "clippers": ("Los Angeles", "US"), "dodgers": ("Los Angeles", "US"),
    "celtics": ("Boston", "US"), "red sox": ("Boston", "US"), "yankees": ("New York City", "US"), "knicks": ("New York City", "US"),
    "warriors": ("San Francisco", "US"), "49ers": ("San Francisco", "US"), "chicago bulls": ("Chicago", "US"),
    "miami heat": ("Miami", "US"), "inter miami": ("Miami", "US"), "dallas cowboys": ("Dallas", "US"),
    "kansas city chiefs": ("Kansas City", "US"), "toronto raptors": ("Toronto", "CA"),
}
_lm_keys = list(LANDMARKS)
CLUB_RE = re.compile(r"(?<!\w)(" + "|".join(map(re.escape, _lm_keys[_lm_keys.index("psg"):])) + r")(?!\w)")
LANDMARK_RE = re.compile(r"(?<!\w)(" + "|".join(sorted(map(re.escape, LANDMARKS), key=len, reverse=True)) + r")(?!\w)")


# Well-known regions & conflict zones (not in GeoNames city list): (lat, lon, cc, names...)
REGIONS = [
    (45.3, 34.4, "UA", "Crimea", "Crimée", "Krim", "Крым", "Крим", "القرم"),
    (48.0, 38.0, "UA", "Donbas", "Donbass", "Донбасс", "Донбас"),
    (13.5, 24.5, "SD", "Darfur", "Darfour"), (14.0, 38.5, "ET", "Tigray"),
    (34.1, 74.8, "IN", "Kashmir", "Cachemire", "Cachemira"), (36.2, 44.0, "IQ", "Kurdistan"),
    (33.0, 35.8, "SY", "Golan", "Golan Heights", "plateau du Golan"), (29.5, 33.8, "EG", "Sinai", "Sinaï"),
    (41.5, 85.0, "CN", "Xinjiang", "新疆"), (31.0, 88.0, "CN", "Tibet", "西藏"),
    (28.5, 65.5, "PK", "Balochistan"), (39.8, 46.75, "AZ", "Nagorno-Karabakh", "Karabakh", "Haut-Karabakh"),
    (47.2, 29.4, "MD", "Transnistria", "Transnistrie"), (43.0, 41.0, "GE", "Abkhazia", "Abkhazie"),
    (9.5, 46.0, "SO", "Somaliland"), (48.8, 11.5, "DE", "Bavaria", "Bayern", "Bavière", "Baviera"),
    (41.8, 1.6, "ES", "Catalonia", "Catalunya", "Catalogne", "Cataluña"),
    (37.4, -4.6, "ES", "Andalusia", "Andalucía", "Andalousie"), (48.7, 2.5, "FR", "Île-de-France"),
    (45.6, 9.8, "IT", "Lombardy", "Lombardia", "Lombardie"), (37.5, 14.0, "IT", "Sicily", "Sicilia", "Sicile"),
    (42.1, 9.1, "FR", "Corsica", "Corse"), (48.1, -2.9, "FR", "Brittany", "Bretagne"),
    (56.8, -4.2, "GB", "Scotland", "Écosse", "Escocia", "Schottland"), (52.3, -3.7, "GB", "Wales", "pays de Galles"),
    (54.6, -6.7, "GB", "Northern Ireland", "Irlande du Nord"), (52.5, -1.5, "GB", "England", "Angleterre"),
    (52.0, -72.0, "CA", "Quebec", "Québec"), (60.0, 100.0, "RU", "Siberia", "Sibérie", "Сибирь"),
    (-45.0, -69.0, "AR", "Patagonia", "Patagonie"), (31.9, 35.3, "PS", "West Bank", "Cisjordanie"),
]

def landmark_place(gz, city, cc):
    best = None
    for c in gz.lookup(norm(city)):
        if c["cc"] == cc and c["level"] == 2 and (best is None or c["pop"] > best["pop"]):
            best = c
    if best is None and cc in gz.countries:
        k = gz.countries[cc]
        best = {"level": 0, "name": k["name"], "cc": cc, "lat": k["lat"], "lon": k["lon"], "pop": 10**9}
    return best


def tokens_with_pos(title):
    return [(m.group(0), m.start()) for m in TOKEN.finditer(title)]


def geocode(title, gz, feed_cc=None):
    """Return best place for the subject of a headline, or None."""
    title = re.sub(r"\bU\.S\.(?=\W|$)", "US", title)
    title = re.sub(r"\bU\.K\.(?=\W|$)", "UK", title)
    low = norm(title)
    for ph in STOP_PHRASES:
        if ph in low:
            low = low.replace(ph, " " * len(ph))
    toks = tokens_with_pos(title)
    is_title_case = sum(1 for t, _ in toks if t[:1].isupper()) > 0.6 * max(len(toks), 1)
    found = []
    n = len(toks)
    for i in range(n):
        for size in (3, 2, 1):
            if i + size > n:
                continue
            words = [toks[j][0] for j in range(i, i + size)]
            phrase = " ".join(words)
            key = norm(phrase).strip("'’-")
            if not key or key in STOP:
                continue
            risky = key in RISKY
            start = toks[i][1]
            if low[start:start + 1] == " ":
                continue  # masked by a stop phrase (club, newspaper title...)
            if key in SHORT_ACRONYMS and not phrase.isupper():
                continue
            cands = gz.lookup(key)
            if not cands and CYR.search(key) and size == 1 and len(key) >= 5:
                # Slavic inflection: "Москве" -> "Москва", "Києві" -> "Київ"
                for cut in (1, 2):
                    cands = gz.lookup(key[:-cut]) or gz.lookup(key[:-cut] + "а") or gz.lookup(key[:-cut] + "я")
                    if cands:
                        break
            if not cands:
                continue
            first = words[0]
            if (LATIN.search(first) or CYR.search(first)) and not first[:1].isupper():
                continue  # proper nouns only
            prev = norm(toks[i - 1][0]) if i > 0 else ""
            for c in cands:
                ok = False
                if c.get("famous"):
                    ok = True
                elif risky:
                    ok = (prev in PREPS) or (feed_cc and c["cc"] == feed_cc and not is_title_case)
                elif c["level"] == 0:
                    ok = True
                elif size >= 2:
                    ok = c["pop"] >= 15000
                elif c["level"] == 1:
                    ok = (feed_cc and c["cc"] == feed_cc) or prev in PREPS
                else:
                    if c["pop"] >= 250000 and not (is_title_case and key in STOP):
                        ok = True
                    elif feed_cc and c["cc"] == feed_cc and c["pop"] >= 80000:
                        ok = True
                    elif prev in PREPS and c["pop"] >= 30000:
                        ok = True
                if ok:
                    found.append((c, start, size))
            if cands:
                break  # longest match wins at this position
    for key, c in gz.cjk:
        pos = title.find(key)
        if pos >= 0:
            found.append((c, pos, 1))
    for m_ in LANDMARK_RE.finditer(low):
        city, cc = LANDMARKS[m_.group(1)]
        c = landmark_place(gz, city, cc)
        if c:
            found.append((c, m_.start(), 2))
    weak = []
    for m_ in LEADER_RE.finditer(title):
        cc = LEADERS.get(m_.group(1).lower())
        k = gz.countries.get(cc)
        if k:
            weak.append(({"level": 0, "name": k["name"], "cc": cc, "lat": k["lat"], "lon": k["lon"],
                          "pop": 10**9, "weak": True}, m_.start(), 1))
    if not found:
        found = weak
    if not found:
        return None

    # Disambiguation: prefer candidates whose country is also named in the headline,
    # then the feed's country, then specificity, then position, then population.
    named_cc = {c["cc"] for c, _, _ in found if c["level"] == 0}

    def score(item):
        c, pos, size = item
        s = c["level"] * 10
        if c["cc"] in named_cc and c["level"] > 0:
            s += 8
        if feed_cc and c["cc"] == feed_cc:
            s += 3
        s -= pos / 40.0
        s += math.log10(max(c["pop"], 10)) * 0.6 if c["level"] > 0 else 0
        return s

    best = max(found, key=score)[0]
    return best


# --------------------------------------------------------------------------- #
# Sources
# --------------------------------------------------------------------------- #
# (country, hl, gl, ceid)
EDITIONS = [
    ("US", "en-US", "US", "US:en"), ("GB", "en-GB", "GB", "GB:en"), ("CA", "en-CA", "CA", "CA:en"),
    ("AU", "en-AU", "AU", "AU:en"), ("IN", "en-IN", "IN", "IN:en"), ("IE", "en-IE", "IE", "IE:en"),
    ("NZ", "en-NZ", "NZ", "NZ:en"), ("ZA", "en-ZA", "ZA", "ZA:en"), ("NG", "en-NG", "NG", "NG:en"),
    ("KE", "en-KE", "KE", "KE:en"), ("GH", "en-GH", "GH", "GH:en"), ("UG", "en-UG", "UG", "UG:en"),
    ("PH", "en-PH", "PH", "PH:en"), ("SG", "en-SG", "SG", "SG:en"), ("MY", "en-MY", "MY", "MY:en"),
    ("PK", "en-PK", "PK", "PK:en"), ("BD", "bn", "BD", "BD:bn"), ("FR", "fr", "FR", "FR:fr"),
    ("BE", "fr", "BE", "BE:fr"), ("CH", "de", "CH", "CH:de"), ("DE", "de", "DE", "DE:de"),
    ("AT", "de", "AT", "AT:de"), ("IT", "it", "IT", "IT:it"), ("ES", "es", "ES", "ES:es"),
    ("PT", "pt-PT", "PT", "PT:pt-150"), ("NL", "nl", "NL", "NL:nl"), ("SE", "sv", "SE", "SE:sv"),
    ("NO", "no", "NO", "NO:no"), ("PL", "pl", "PL", "PL:pl"), ("CZ", "cs", "CZ", "CZ:cs"),
    ("HU", "hu", "HU", "HU:hu"), ("RO", "ro", "RO", "RO:ro"), ("GR", "el", "GR", "GR:el"),
    ("UA", "uk", "UA", "UA:uk"), ("RU", "ru", "RU", "RU:ru"), ("TR", "tr", "TR", "TR:tr"),
    ("IL", "he", "IL", "IL:he"), ("EG", "ar", "EG", "EG:ar"), ("SA", "ar", "SA", "SA:ar"),
    ("AE", "ar", "AE", "AE:ar"), ("LB", "ar", "LB", "LB:ar"), ("MA", "fr", "MA", "MA:fr"),
    ("SN", "fr", "SN", "SN:fr"), ("MX", "es-419", "MX", "MX:es-419"), ("AR", "es-419", "AR", "AR:es-419"),
    ("CO", "es-419", "CO", "CO:es-419"), ("CL", "es-419", "CL", "CL:es-419"), ("PE", "es-419", "PE", "PE:es-419"),
    ("VE", "es-419", "VE", "VE:es-419"), ("CU", "es-419", "CU", "CU:es-419"), ("BR", "pt-BR", "BR", "BR:pt-419"),
    ("CN", "zh-CN", "CN", "CN:zh-Hans"), ("TW", "zh-TW", "TW", "TW:zh-Hant"), ("HK", "zh-HK", "HK", "HK:zh-Hant"),
    ("JP", "ja", "JP", "JP:ja"), ("KR", "ko", "KR", "KR:ko"), ("ID", "id", "ID", "ID:id"),
    ("TH", "th", "TH", "TH:th"), ("VN", "vi", "VN", "VN:vi"),
]
SECTIONS = ["WORLD", "NATION", "BUSINESS", "TECHNOLOGY", "ENTERTAINMENT", "SPORTS", "SCIENCE", "HEALTH"]

# Local news for big cities: (city, country, edition-index-in-EDITIONS by cc)
GEO_CITIES = """
New York|US;Los Angeles|US;Chicago|US;Houston|US;Phoenix|US;Philadelphia|US;San Francisco|US;Seattle|US;Miami|US;
Atlanta|US;Boston|US;Washington|US;Dallas|US;Denver|US;Detroit|US;Las Vegas|US;New Orleans|US;Minneapolis|US;
Toronto|CA;Montreal|CA;Vancouver|CA;Mexico City|MX;Guadalajara|MX;Monterrey|MX;Bogota|CO;Medellin|CO;Lima|PE;
Santiago|CL;Buenos Aires|AR;Caracas|VE;Havana|CU;Sao Paulo|BR;Rio de Janeiro|BR;Brasilia|BR;Salvador|BR;
London|GB;Manchester|GB;Birmingham|GB;Glasgow|GB;Edinburgh|GB;Dublin|IE;Paris|FR;Lyon|FR;Marseille|FR;
Toulouse|FR;Lille|FR;Bordeaux|FR;Nantes|FR;Strasbourg|FR;Brussels|BE;Amsterdam|NL;Rotterdam|NL;Berlin|DE;
Munich|DE;Hamburg|DE;Frankfurt|DE;Cologne|DE;Vienna|AT;Zurich|CH;Geneva|CH;Madrid|ES;Barcelona|ES;Valencia|ES;
Seville|ES;Lisbon|PT;Porto|PT;Rome|IT;Milan|IT;Naples|IT;Turin|IT;Stockholm|SE;Oslo|NO;Warsaw|PL;Krakow|PL;
Prague|CZ;Budapest|HU;Bucharest|RO;Athens|GR;Kyiv|UA;Kharkiv|UA;Odesa|UA;Lviv|UA;Moscow|RU;Saint Petersburg|RU;
Istanbul|TR;Ankara|TR;Tel Aviv|IL;Jerusalem|IL;Beirut|LB;Cairo|EG;Riyadh|SA;Dubai|AE;Casablanca|MA;Dakar|SN;
Lagos|NG;Abuja|NG;Nairobi|KE;Accra|GH;Kampala|UG;Johannesburg|ZA;Cape Town|ZA;Mumbai|IN;Delhi|IN;Bangalore|IN;
Kolkata|IN;Chennai|IN;Hyderabad|IN;Karachi|PK;Lahore|PK;Dhaka|BD;Bangkok|TH;Ho Chi Minh City|VN;Hanoi|VN;
Jakarta|ID;Manila|PH;Singapore|SG;Kuala Lumpur|MY;Hong Kong|HK;Taipei|TW;Shanghai|CN;Beijing|CN;Shenzhen|CN;
Tokyo|JP;Osaka|JP;Seoul|KR;Busan|KR;Sydney|AU;Melbourne|AU;Brisbane|AU;Perth|AU;Auckland|NZ
""".replace("\n", "")

CURATED = [
    ("https://feeds.bbci.co.uk/news/world/rss.xml", "en"), ("https://feeds.bbci.co.uk/news/world/africa/rss.xml", "en"),
    ("https://feeds.bbci.co.uk/news/world/asia/rss.xml", "en"), ("https://feeds.bbci.co.uk/news/world/europe/rss.xml", "en"),
    ("https://feeds.bbci.co.uk/news/world/latin_america/rss.xml", "en"), ("https://feeds.bbci.co.uk/news/world/middle_east/rss.xml", "en"),
    ("https://feeds.bbci.co.uk/news/world/us_and_canada/rss.xml", "en"), ("https://www.aljazeera.com/xml/rss/all.xml", "en"),
    ("https://www.france24.com/en/rss", "en"), ("https://www.france24.com/fr/rss", "fr"),
    ("https://rss.dw.com/rdf/rss-en-world", "en"), ("https://www.theguardian.com/world/rss", "en"),
    ("https://rss.nytimes.com/services/xml/rss/nyt/World.xml", "en"), ("https://www.lemonde.fr/international/rss_full.xml", "fr"),
    ("https://feeds.npr.org/1004/rss.xml", "en"), ("https://www.africanews.com/feed/rss", "en"),
    ("https://www.euronews.com/rss?format=mrss&level=theme&name=news", "en"), ("https://www.themoscowtimes.com/rss/news", "en"),
    ("https://www.japantimes.co.jp/feed/", "en"), ("https://www.scmp.com/rss/91/feed", "en"),
    ("https://www.cbc.ca/webfeed/rss/rss-world", "en"), ("https://www.rfi.fr/fr/rss", "fr"), ("https://www.rfi.fr/en/rss", "en"),
    ("https://www.lefigaro.fr/rss/figaro_international.xml", "fr"), ("https://www.spiegel.de/international/index.rss", "en"),
    ("https://www.independent.co.uk/news/world/rss", "en"), ("https://www.latimes.com/world-nation/rss2.0.xml", "en"),
    ("https://kyivindependent.com/news-archive/rss/", "en"), ("https://www.timesofisrael.com/feed/", "en"),
    ("https://timesofindia.indiatimes.com/rssfeeds/296589292.cms", "en"), ("https://www.straitstimes.com/news/world/rss.xml", "en"),
    ("https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/section/internacional/portada", "es"),
    ("https://allafrica.com/tools/headlines/rdf/latest/headlines.rdf", "en"), ("https://www.abc.net.au/news/feed/51120/rss.xml", "en"),
]


def clean_text(s, limit=None):
    if not s:
        return ""
    if "â€" in s or "Ã" in s:                              # UTF-8 read as Latin-1 upstream
        try:
            s = s.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            for bad, good in (("â€™", "’"), ("â€˜", "‘"), ("â€œ", "“"), ("â€\x9d", "”"), ("â€“", "–"),
                              ("â€”", "—"), ("â€\"", "—"), ("â€¦", "…"), ("Ã©", "é"), ("Ã¨", "è"), ("Ã ", "à")):
                s = s.replace(bad, good)
    s = html.unescape(s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    if limit and len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0] + "…"
    return s


def parse_date(s):
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d
    except Exception:  # noqa: BLE001
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.strptime(s.strip(), fmt)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def parse_rss(xml_text):
    """Return list of dicts(title, link, date, source, desc). Handles RSS 2.0, RDF and Atom."""
    items = []
    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
    except ET.ParseError:
        return items
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        d = {}
        for ch in el:
            t = ch.tag.split("}")[-1]
            if t == "title":
                d["title"] = (ch.text or "").strip()
            elif t == "link":
                d["link"] = (ch.text or ch.attrib.get("href") or "").strip()
            elif t in ("pubDate", "published", "updated", "date"):
                d.setdefault("date", (ch.text or "").strip())
            elif t == "source":
                d["source"] = (ch.text or "").strip()
            elif t in ("description", "summary", "encoded"):
                d.setdefault("desc", ch.text or "")
        if d.get("title") and d.get("link"):
            items.append(d)
    return items


def split_source(title, source):
    """Google News titles end with ' - Source'."""
    if source and title.endswith(" - " + source):
        return title[: -len(source) - 3].strip()
    # "Headline | News | site.com", "Headline – Site Name", "Commentez sur l'article ..."
    title = re.sub(r"^(Commentez sur l'article|Comment on|Tag:|Watch:|WATCH:|LIVE:|VIDEO:)\s*", "", title).strip(' "«»')
    for _ in range(3):
        m = re.match(r"^(.*\S)\s+[-–—|·•:]\s+([^-–—|·•]{2,45})$", title)
        if not m:
            break
        domain = re.search(r"\.(com|net|org|co|news|info|fr|de|uk|in|au)\b|^\s*(news|opinion|sports?|business|world|local|politics)\s*$", m.group(2), re.I)
        if len(m.group(1)) <= (8 if domain else 25):
            break
        tail = m.group(2)
        if m.group(0)[len(m.group(1)):].strip()[:1] == ":" and not re.search(r"\.(com|net|org|co|news|info|fr|de|uk)\b|news|radio|tv|times|post|daily|journal", tail, re.I):
            break                       # a real colon in the sentence, not a site name
        title = m.group(1)
    return title


def gn_url(kind, value, ed):
    cc, hl, gl, ceid = ed
    if kind == "top":
        return f"https://news.google.com/rss?hl={hl}&gl={gl}&ceid={ceid}"
    if kind == "section":
        return f"https://news.google.com/rss/headlines/section/topic/{value}?hl={hl}&gl={gl}&ceid={ceid}"
    q = urllib.request.quote(value)
    return f"https://news.google.com/rss/headlines/section/geo/{q}?hl={hl}&gl={gl}&ceid={ceid}"


def collect_google(gz):
    ed_by_cc = {e[0]: e for e in EDITIONS}
    jobs = []
    for ed in EDITIONS:
        jobs.append(("top", None, ed, None))
        for s in SECTIONS:
            jobs.append(("section", s, ed, None))
    seen_city = set()
    for pair in GEO_CITIES.split(";"):
        if "|" not in pair:
            continue
        city, cc = [x.strip() for x in pair.split("|")]
        ed = ed_by_cc.get(cc)
        if ed:
            jobs.append(("geo", city, ed, city)); seen_city.add((cc, norm(city)))
    # local press: Google News' local page of the biggest cities of every edition's country
    for cc, ed in ed_by_cc.items():
        n = LOCAL_PER_COUNTRY * (3 if cc in ("US", "IN", "BR", "CN") else 1)
        for pop, city in gz.big.get(cc, [])[:n]:
            if (cc, norm(city)) not in seen_city:
                seen_city.add((cc, norm(city)))
                jobs.append(("geo", city, ed, city))
    log(f"google news: {len(jobs)} feeds")

    def run(job):
        kind, value, ed, city = job
        return job, parse_rss(fetch(gn_url(kind, value, ed)))

    out = []
    results = fetch_many(jobs, run, workers=10)
    for res in results:
        if not res:
            continue
        (kind, value, ed, city), items = res
        cc, hl = ed[0], ed[1].split("-")[0]
        for it in items:
            src = it.get("source", "")
            title = clean_text(split_source(it["title"], src))
            if len(title) < 15:
                continue
            place = geocode(title, gz, feed_cc=cc)
            if kind == "geo" and place is not None and place["level"] == 0 and place.get("cc") == cc:
                place = None                       # "France" in Lyon's local news: the story is in Lyon
            if place is None:
                if kind == "geo":
                    place = geocode(city, gz, feed_cc=cc)
                elif kind == "section" and value == "NATION":
                    c = gz.countries.get(cc)
                    if c:
                        place = {"level": 0, "name": c["name"], "cc": cc, "lat": c["lat"], "lon": c["lon"]}
            if place is None:
                continue
            out.append(make_article(
                title=title, url=it["link"], source=src or "Google News", lang=hl,
                date=parse_date(it.get("date")), place=place, gz=gz,
                cat=classify(title, section=value if kind == "section" else None),
                origin="gnews"))
    log(f"google news: {len(out)} geolocated items from {sum(1 for r in results if r)} feeds")
    return out


def collect_curated(gz):
    def run(pair):
        url, lang = pair
        return pair, parse_rss(fetch(url))
    out = []
    for res in fetch_many(CURATED, run, workers=8):
        if not res:
            continue
        (url, lang), items = res
        host = re.sub(r"^www\.|^feeds\.|^rss\.", "", url.split("/")[2])
        for it in items:
            title = clean_text(it["title"])
            if len(title) < 15:
                continue
            desc = clean_text(it.get("desc"), 280)
            place = geocode(title, gz) or (geocode(desc, gz) if desc else None)
            if place is None:
                continue
            out.append(make_article(
                title=title, url=it["link"], source=it.get("source") or host, lang=lang,
                date=parse_date(it.get("date")), place=place, gz=gz,
                cat=classify(title, desc), snippet=desc, origin="rss"))
    log(f"curated rss: {len(out)} geolocated items")
    return out


# ------------------------------- GDELT GKG ---------------------------------- #
GKG_TITLE = re.compile(r"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.S)
GKG_LANG = re.compile(r"srclc:(\w+)")


def gkg_urls():
    # GDELT publishes every 15 min; files appear a few minutes after the slot.
    t = NOW - timedelta(minutes=NOW.minute % 15 + 15, seconds=NOW.second, microseconds=NOW.microsecond)
    urls = []
    for i in range(GKG_FILES):
        ts = (t - timedelta(minutes=15 * i)).strftime("%Y%m%d%H%M%S")
        urls.append(f"https://data.gdeltproject.org/gdeltv2/{ts}.gkg.csv.zip")
        urls.append(f"https://data.gdeltproject.org/gdeltv2/{ts}.translation.gkg.csv.zip")
    if WEEK_BACKFILL:
        # first run: the older days of the week, one 15-min slice every 2 hours
        for h in range(WINDOW_H, WEEK_DAYS * 24, 2):
            ts = (t - timedelta(hours=h)).strftime("%Y%m%d%H%M%S")
            urls.append(f"https://data.gdeltproject.org/gdeltv2/{ts}.gkg.csv.zip")
            urls.append(f"https://data.gdeltproject.org/gdeltv2/{ts}.translation.gkg.csv.zip")
    if GKG_BACKFILL:
        # first run / empty history: every 15-min slice over the whole window
        for q in range(GKG_FILES, WINDOW_H * 4):
            ts = (t - timedelta(minutes=15 * q)).strftime("%Y%m%d%H%M%S")
            urls.append(f"https://data.gdeltproject.org/gdeltv2/{ts}.gkg.csv.zip")
            urls.append(f"https://data.gdeltproject.org/gdeltv2/{ts}.translation.gkg.csv.zip")
    return urls


def parse_gkg_zip(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        name = z.namelist()[0]
        with z.open(name) as fh:
            text = io.TextIOWrapper(fh, "utf-8", errors="replace")
            for row in csv.reader(text, delimiter="\t", quoting=csv.QUOTE_NONE):
                if len(row) >= 27:
                    yield row


def best_gkg_location(field):
    """V2EnhancedLocations: Type#FullName#CC#ADM1#ADM2#Lat#Lon#FeatureID#Offset;..."""
    agg = {}
    for part in field.split(";"):
        p = part.split("#")
        if len(p) < 9:
            continue
        try:
            typ = int(p[0]); lat = float(p[5]); lon = float(p[6]); off = int(p[8] or 0)
        except ValueError:
            continue
        if lat == 0 and lon == 0:
            continue
        key = p[7] or p[1]
        a = agg.get(key)
        if a is None:
            agg[key] = {"typ": typ, "full": p[1], "lat": lat, "lon": lon, "n": 1, "off": off, "fips": p[2]}
        else:
            a["n"] += 1
            a["off"] = min(a["off"], off)
    if not agg:
        return None
    level = {1: 0, 2: 1, 5: 1, 3: 2, 4: 2}

    def score(a):
        return a["n"] * 2 + level.get(a["typ"], 0) * 1.5 - a["off"] / 1500.0

    a = max(agg.values(), key=score)
    parts = [x.strip() for x in a["full"].split(",") if x.strip()]
    country = parts[-1] if parts else ""
    name = parts[0] if parts else country
    mentions = sum(b["n"] for b in agg.values() if b["fips"] == a["fips"])
    return {"level": level.get(a["typ"], 0), "name": name, "country": country, "fips": a["fips"],
            "n": a["n"], "mentions": mentions, "lat": a["lat"], "lon": a["lon"]}


TLD_CC = {"uk": "GB"}


def tld_cc(url):
    """Country code of a national domain (.vn -> VN); '' for .com / .org / .net and the like."""
    try:
        host = url.split("/")[2].split(":")[0].lower()
    except IndexError:
        return ""
    tld = host.rsplit(".", 1)[-1]
    if len(tld) != 2:
        return ""
    return TLD_CC.get(tld, tld.upper())


def collect_gdelt(gz):
    out, seen_files = [], 0

    def run(u):
        return u, fetch(u, timeout=60, binary=True)

    for res in fetch_many(gkg_urls(), run, workers=8):
        if not res:
            continue
        url, raw = res
        seen_files += 1
        translated = ".translation." in url
        for row in parse_gkg_zip(raw):
            if row[2] != "1":                      # web documents only
                continue
            m = GKG_TITLE.search(row[26])
            if not m:
                continue
            title = clean_text(m.group(1))
            title = split_source(title, "")
            if len(title) < 20 or len(title) > 260:
                continue
            loc = best_gkg_location(row[10])
            if loc is None:
                continue
            themes = [t.split(",")[0] for t in row[7].split(";") if t]
            try:
                date = datetime.strptime(row[1], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
            except ValueError:
                date = None
            lang = "en"
            if translated:
                lm = GKG_LANG.search(row[25])
                lang = (lm.group(1) if lm else "xx")[:3]
            cc = gz.fips.get(loc["fips"], "")
            hit = geocode(title, gz, feed_cc=cc or None)
            if hit is not None and not hit.get("weak"):
                place = dict(hit)                                 # the headline names the place
                bump("gdelt_place", "title")
            else:
                # GDELT's own location: only if it is precise, or the country dominates the text
                if loc["level"] == 0 and loc["mentions"] < 3:
                    bump("gdelt_place", "dropped")
                    continue
                # a national newspaper (.vn) rarely covers a place that GDELT mentions only once or twice
                # in another country: the page was probably tagged by a stray name (Shopee -> Shanghai)
                home = tld_cc(row[4])
                if home and home != cc and loc["n"] < 3 and loc["mentions"] < 4 and gz.countries.get(home):
                    cc = home
                    loc = dict(loc, level=0)
                    bump("gdelt_place", "home_country")
                k = gz.countries.get(cc)
                if not k:
                    bump("gdelt_place", "dropped")
                    continue
                if loc["level"] == 0:
                    place = {"level": 0, "name": k["name"], "cc": cc, "lat": k["lat"], "lon": k["lon"]}
                else:
                    place = {"level": loc["level"], "name": loc["name"], "cc": cc,
                             "lat": loc["lat"], "lon": loc["lon"]}
                bump("gdelt_place", "gdelt")
            out.append(make_article(
                title=title, url=row[4], source=row[3], lang=lang, date=date, place=place, gz=gz,
                cat=classify(title, gkg_themes=themes), origin="gdelt"))
    log(f"gdelt gkg: {len(out)} items from {seen_files} files")
    return out


# --------------------------------------------------------------------------- #
# Assemble
# --------------------------------------------------------------------------- #
ISO3 = {"eng": "en", "fra": "fr", "spa": "es", "deu": "de", "ita": "it", "por": "pt", "rus": "ru",
        "ukr": "uk", "ara": "ar", "zho": "zh", "jpn": "ja", "kor": "ko", "heb": "he", "tur": "tr",
        "pol": "pl", "nld": "nl", "swe": "sv", "fas": "fa", "hin": "hi", "ind": "id", "tha": "th",
        "ell": "el", "ron": "ro", "hun": "hu", "ces": "cs", "vie": "vi", "bul": "bg", "srp": "sr",
        "hrv": "hr", "slv": "sl", "slk": "sk", "fin": "fi", "sqi": "sq", "bel": "be", "kat": "ka",
        "mkd": "mk", "ben": "bn", "tel": "te", "dan": "da", "aze": "az", "cat": "ca", "nep": "ne",
        "urd": "ur", "msa": "ms", "zsm": "ms", "mar": "mr", "bos": "bs", "lav": "lv", "lit": "lt",
        "est": "et", "nor": "no", "nob": "nb", "tam": "ta", "mal": "ml", "kan": "kn", "guj": "gu",
        "pan": "pa", "sin": "si", "khm": "km", "mya": "my", "amh": "am", "som": "so", "swa": "sw",
        "hye": "hy", "kaz": "kk", "uzb": "uz", "mon": "mn", "tgl": "tl", "fil": "tl", "isl": "is",
        "glg": "gl", "eus": "eu", "afr": "af", "pus": "ps", "kur": "ku", "bod": "bo", "lao": "lo"}


# country-level articles sit on the country's centre; for these the centre GDELT gives is in the sea
COUNTRY_POINT = {"GR": (39.2, 22.0), "ID": (-7.3, 110.2), "LY": (27.5, 17.0), "PH": (15.6, 121.0),
                 "HK": (22.38, 114.13), "HT": (19.0, -72.3), "BS": (25.06, -77.34), "MZ": (-18.0, 35.0),
                 "GM": (13.45, -15.5), "GW": (12.0, -15.0), "CV": (14.93, -23.51), "GQ": (1.6, 10.4),
                 "MO": (22.2, 113.55), "GP": (16.25, -61.55), "DK": (55.6, 9.4), "NZ": (-41.5, 172.8),
                 "JP": (36.2, 138.3), "CL": (-33.5, -70.6), "NO": (61.5, 9.5), "MY": (3.8, 102.2),
                 "HR": (45.4, 16.0), "IT": (42.8, 12.6), "MV": (4.18, 73.51), "FJ": (-17.8, 178.0)}


def make_article(title, url, source, lang, date, place, gz, cat, origin, snippet=""):
    if place.get("level") == 0 and place.get("cc") in COUNTRY_POINT:
        la, lo = COUNTRY_POINT[place["cc"]]
        place = dict(place, lat=la, lon=lo)
    if gz is not None:
        before = place.get("level")
        place = refine_local(title + (" " + snippet[:200] if snippet else ""), place, gz)
        if place.get("level") == 3 and before != 3:
            bump("local", "refined")
    if gz is not None and "country" not in place:
        c = gz.countries.get(place.get("cc"), {})
        country = c.get("name", place.get("cc", ""))
    else:
        country = place.get("country", "")
    label = place["name"] if place["level"] == 0 or place["name"] == country else f"{place['name']}, {country}"
    if place.get("level") == 3 and place.get("area") and norm(place["area"]) not in (norm(place["name"]), norm(country)):
        label = f"{place['name']}, {place['area']}, {country}"
    ts = int((date or NOW).timestamp())
    return {
        "t": title, "u": url, "s": (source or "")[:60], "l": ISO3.get(lang, lang)[:2],
        "ts": ts, "lat": round(place["lat"], 3), "lon": round(place["lon"], 3),
        "p": label[:80], "pr": place["level"], "c": cat, "cc": place.get("cc", ""), "sn": snippet, "o": origin,
    }


def cap_hours(items, limit):
    """At most `limit` articles, the same share for every hour; precise places and Google News first."""
    buckets = {}
    for a in items:
        buckets.setdefault(a["ts"] // 3600, []).append(a)
    quota = max(1, limit // max(1, len(buckets)))
    out = []
    for lst in buckets.values():
        lst.sort(key=lambda a: (0 if a.get("o") == "gnews" else 1, -a.get("pr", 0), -a["ts"]))
        out += lst[:quota]
    return out


def write_tiles(items, folder="tiles", extra=None):
    """Split the full set into a quadtree of lon/lat tiles of at most TILE_MAX articles.
    tiles/index.json lists them with their bounds; the page loads the ones it is looking at."""
    tdir = os.path.join(OUT, folder)
    if os.path.isdir(tdir):
        for f in os.listdir(tdir):
            os.remove(os.path.join(tdir, f))
    os.makedirs(tdir, exist_ok=True)
    index = []

    def split(lst, z, x, y, w, s_, e, n):
        if len(lst) > TILE_MAX and z < 12:
            mx, my = (w + e) / 2, (s_ + n) / 2
            quads = {(0, 0): [], (1, 0): [], (0, 1): [], (1, 1): []}
            for a in lst:
                quads[(1 if a["lon"] >= mx else 0, 1 if a["lat"] < my else 0)].append(a)
            for (qx, qy), sub in quads.items():
                if sub:
                    split(sub, z + 1, x * 2 + qx, y * 2 + qy,
                          mx if qx else w, s_ if qy else my, e if qx else mx, my if qy else n)
            return
        tid = f"{z}-{x}-{y}"
        lst.sort(key=lambda a: -a["ts"])
        with open(os.path.join(tdir, tid + ".json"), "w", encoding="utf-8") as fh:
            json.dump({"articles": lst}, fh, ensure_ascii=False, separators=(",", ":"))
        index.append({"id": tid, "b": [w, s_, e, n], "n": len(lst)})

    split(items, 0, 0, 0, -180.0, -90.0, 180.0, 90.0)
    with open(os.path.join(tdir, "index.json"), "w", encoding="utf-8") as fh:
        json.dump({"generated": NOW.isoformat(), "count": len(items), "tiles": index, **(extra or {})}, fh, separators=(",", ":"))
    log(f"{folder}: {len(index)} tiles for {len(items)} articles")


def url_key(u):
    u = re.sub(r"[?#].*$", "", u.strip().lower())
    return re.sub(r"^https?://(www\.)?", "", u).rstrip("/")


def title_key(t):
    return re.sub(r"\W+", "", norm(t))[:90]


def cap_per_hour(items, cutoff, limit=None):
    """Keep the whole time window, not just the latest hours.

    GDELT alone yields thousands of geolocated articles an hour, so keeping the newest MAX_TOTAL
    would fill the map with the last few hours. Each hour gets an equal share; within an hour,
    hand-picked feeds and Google News come before GDELT, and precise places before country-level
    ones. Share left unused by quiet hours goes to the newest leftovers."""
    limit = limit or MAX_TOTAL
    quota = max(1, limit // max(1, WINDOW_H))
    origin_rank = {"rss": 0, "gnews": 1, "gdelt": 2}
    buckets = {}
    for a in items:
        buckets.setdefault((a["ts"] - cutoff) // 3600, []).append(a)
    kept, spill = [], []
    for hour, group in buckets.items():
        group.sort(key=lambda a: (origin_rank.get(a.get("o"), 3), -a.get("pr", 0), -a["ts"]))
        kept += group[:quota]
        spill += group[quota:]
    room = limit - len(kept)
    if room > 0:
        spill.sort(key=lambda a: a["ts"], reverse=True)
        kept += spill[:room]
    kept.sort(key=lambda a: a["ts"], reverse=True)
    return kept


def write_archive(current):
    """Daily archive for the calendar: out/days/YYYY-MM-DD.json (UTC days) plus out/days.json, the
    list of days available. Each run adds what it collected to the days it touches and carries
    the older days over from the previous data, keeping the last KEEP_DAYS days."""
    out_dir = os.path.join(OUT, "days")
    os.makedirs(out_dir, exist_ok=True)
    first_day = (NOW - timedelta(days=KEEP_DAYS - 1)).strftime("%Y-%m-%d")
    by_day = {}
    for a in current:
        d = datetime.fromtimestamp(a["ts"], timezone.utc).strftime("%Y-%m-%d")
        if d >= first_day:
            by_day.setdefault(d, []).append(a)
    old = {}
    if PREV_DAYS and os.path.isdir(PREV_DAYS):
        for name in os.listdir(PREV_DAYS):
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", name) and name[:10] >= first_day:
                old[name[:10]] = os.path.join(PREV_DAYS, name)
    days = sorted(set(by_day) | set(old))
    index = []
    for d in days:
        items = list(by_day.get(d, []))
        if d in old:
            try:
                prev_items = json.load(open(old[d], encoding="utf-8")).get("articles", [])
            except Exception as e:  # noqa: BLE001
                log("cannot read archive", d, e); prev_items = []
            if not items:                                    # untouched day: copy as is
                with open(os.path.join(out_dir, d + ".json"), "w", encoding="utf-8") as fh:
                    json.dump({"day": d, "articles": prev_items}, fh, ensure_ascii=False, separators=(",", ":"))
                index.append({"day": d, "count": len(prev_items)})
                continue
            items += prev_items
        seen, merged = set(), []
        for a in items:
            k = url_key(a["u"])
            if k in seen:
                continue
            seen.add(k); merged.append(a)
        start = int(datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
        quota = max(1, DAY_MAX // 24)
        kept, count = [], {}
        for a in sorted(merged, key=lambda a: a["ts"], reverse=True):
            h = (a["ts"] - start) // 3600
            if count.get(h, 0) < quota:
                count[h] = count.get(h, 0) + 1
                kept.append(a)
        with open(os.path.join(out_dir, d + ".json"), "w", encoding="utf-8") as fh:
            json.dump({"day": d, "articles": kept}, fh, ensure_ascii=False, separators=(",", ":"))
        index.append({"day": d, "count": len(kept)})
    with open(os.path.join(OUT, "days.json"), "w", encoding="utf-8") as fh:
        json.dump({"generated": NOW.isoformat(), "days": index}, fh, ensure_ascii=False, separators=(",", ":"))
    log("archive:", ", ".join(f"{x['day']}={x['count']}" for x in index))


# --------------------------------------------------------------------------- #
# Previews: the short summary each newspaper publishes for link previews
# (og:description / twitter:description / description), read from the <head>
# of the article page only, like a chat app unfurling a link.
# --------------------------------------------------------------------------- #
PREVIEW_BUDGET = float(os.environ.get("WNM_PREVIEW_BUDGET", "600"))   # seconds per run
PREVIEW_MAX = int(os.environ.get("WNM_PREVIEW_MAX", "30000"))         # pages per run
PREVIEW_WORKERS = int(os.environ.get("WNM_PREVIEW_WORKERS", "64"))
PREVIEW_LEN = 320
PREVIEW_UA = "Mozilla/5.0 (compatible; WorldNewsMapBot/2.0; link preview; +https://thomitoka.github.io/Worldnewsmap/)"
_META = re.compile(rb"<meta\b[^>]*>", re.I)
_ATTR = re.compile(rb"""([a-zA-Z:_-]+)\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))""")
_CHARSET = re.compile(rb"""charset\s*=\s*["']?([\w-]+)""", re.I)
NO_PREVIEW_HOSTS = ("news.google.com", "youtube.com", "youtu.be", "facebook.com", "x.com", "twitter.com",
                    "instagram.com", "tiktok.com", "msn.com")
BOILER = re.compile(r"(?i)^(read (more|the latest)|click here|subscribe|sign up|latest news|breaking news|"
                    r"actualités?|noticias|nachrichten|notizie)\b|cookies?|javascript|404|page not found|"
                    r"access denied|captcha|log ?in to")


def _head_bytes(url, timeout=7, cap=300_000):
    req = urllib.request.Request(url, headers={
        "User-Agent": PREVIEW_UA, "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en;q=0.8,*;q=0.5", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if "html" not in (r.headers.get("Content-Type") or "html").lower():
            return b"", ""
        gzipped = (r.headers.get("Content-Encoding") or "").lower() == "gzip"
        buf = b""
        while len(buf) < cap:
            chunk = r.read(32768)
            if not chunk:
                break
            buf += chunk
            if not gzipped and b"</head" in buf[-40000:].lower():
                break
        if gzipped:
            try:
                buf = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(buf)
            except Exception:  # noqa: BLE001
                return b"", ""
        cs = r.headers.get_content_charset() or ""
    if not cs:
        m = _CHARSET.search(buf[:4000])
        cs = m.group(1).decode("ascii", "ignore") if m else "utf-8"
    return buf, cs


def extract_image(buf, base_url):
    """The picture the newspaper chose for link previews (og:image), as an absolute https URL."""
    from urllib.parse import urljoin
    end = buf.lower().find(b"</head")
    head = buf[:end] if end > 0 else buf[:200_000]
    for m in _META.finditer(head):
        attrs = {}
        for a in _ATTR.finditer(m.group(0)):
            attrs[a.group(1).lower()] = a.group(3) if a.group(3) is not None else (a.group(4) if a.group(4) is not None else a.group(5))
        name = (attrs.get(b"property") or attrs.get(b"name") or b"").lower()
        if name in (b"og:image", b"og:image:secure_url", b"twitter:image", b"twitter:image:src") and attrs.get(b"content"):
            u = html.unescape(attrs[b"content"].decode("utf-8", "replace")).strip()
            u = urljoin(base_url, u)
            if u.startswith("http://"):
                u = "https://" + u[7:]
            if u.startswith("https://") and len(u) < 400 and not re.search(r"(?i)(logo|favicon|default|placeholder|sprite)[^/]*$", u):
                return u
    return ""


def extract_preview(buf, cs, title=""):
    end = buf.lower().find(b"</head")
    head = buf[:end] if end > 0 else buf[:200_000]
    found = {}
    for m in _META.finditer(head):
        attrs = {}
        for a in _ATTR.finditer(m.group(0)):
            attrs[a.group(1).lower()] = a.group(3) if a.group(3) is not None else (a.group(4) if a.group(4) is not None else a.group(5))
        name = (attrs.get(b"property") or attrs.get(b"name") or b"").lower()
        if name in (b"og:description", b"twitter:description", b"description", b"og:image", b"og:image:secure_url",
                    b"twitter:image", b"twitter:image:src") and attrs.get(b"content"):
            found.setdefault(name, attrs[b"content"])
    for k in (b"og:description", b"twitter:description", b"description"):
        if k in found:
            try:
                txt = found[k].decode(cs, "replace")
            except LookupError:
                txt = found[k].decode("utf-8", "replace")
            txt = clean_text(txt)
            if len(txt) < 40 or BOILER.search(txt[:80]):
                continue
            if title and title_key(txt)[:60] == title_key(title)[:60]:
                continue                                    # just the headline again
            if len(txt) > PREVIEW_LEN:
                txt = txt[:PREVIEW_LEN].rsplit(" ", 1)[0].rstrip(",;:-–—") + "…"
            return txt
    return ""


def fetch_previews(articles, first_keys):
    """Fill a["sn"] for articles that have none yet; a["sf"] = 1 marks a page already tried."""
    from urllib.parse import urlsplit
    import threading
    # sf: 1 = page read before pictures were kept (read again, after the new ones), 2 = done
    todo = [a for a in articles if (a.get("sf") or 0) < 2 and a.get("u", "").startswith("http")
            and not any(h in urlsplit(a["u"]).netloc for h in NO_PREVIEW_HOSTS)]
    todo.sort(key=lambda a: (bool(a.get("sf")), url_key(a["u"]) not in first_keys, -a["ts"]))
    todo = todo[:PREVIEW_MAX]
    if not todo:
        return
    t0 = time.time()
    per_host, lock = {}, threading.Lock()
    got = [0, 0, 0]

    def one(a):
        if time.time() - t0 > PREVIEW_BUDGET:
            return
        host = urlsplit(a["u"]).netloc.lower()
        with lock:
            sem = per_host.setdefault(host, threading.Semaphore(3))   # be gentle with each site
        with sem:
            if time.time() - t0 > PREVIEW_BUDGET:
                return
            a["sf"] = 2
            try:
                buf, cs = _head_bytes(a["u"])
                txt = extract_preview(buf, cs, a.get("t", "")) if buf else ""
                img = extract_image(buf, a["u"]) if buf else ""
            except Exception:  # noqa: BLE001
                txt, img = "", ""
            if txt and not a.get("sn"):
                a["sn"] = txt
            if txt:
                got[0] += 1
            if img:
                a["im"] = img
                got[2] += 1
            got[1] += 1

    with ThreadPoolExecutor(PREVIEW_WORKERS) as ex:
        list(ex.map(one, todo))
    log(f"previews: {got[0]} found, {got[2]} pictures, on {got[1]} pages in {time.time() - t0:.0f}s "
        f"({len(todo) - got[1]} left for the next run)")
    STATS["previews"] = {"found": got[0], "pictures": got[2], "tried": got[1], "queued": len(todo)}


def main():
    t0 = time.time()
    os.makedirs(OUT, exist_ok=True)
    gz = load_gazetteer()

    batches = []
    for name, fn in (("gdelt", lambda: collect_gdelt(gz)), ("gnews", lambda: collect_google(gz)),
                     ("rss", lambda: collect_curated(gz))):
        try:
            items = fn()
        except Exception as e:  # noqa: BLE001
            log(f"!! {name} failed: {e}")
            STATS["errors"].append(f"{name}: {e}")
            items = []
        batches.append(items)

    prev = []
    prev_tiles = os.path.join(os.path.dirname(PREV), "tiles", "index.json") if PREV else ""
    if prev_tiles and os.path.exists(prev_tiles):
        try:
            for tinfo in json.load(open(prev_tiles, encoding="utf-8"))["tiles"]:
                prev += json.load(open(os.path.join(os.path.dirname(prev_tiles), tinfo["id"] + ".json"), encoding="utf-8"))["articles"]
            log(f"previous run (tiles): {len(prev)} articles")
        except Exception as e:  # noqa: BLE001
            log("cannot read previous tiles:", e); prev = []
    if not prev and PREV and os.path.exists(PREV):
        try:
            prev = json.load(open(PREV, encoding="utf-8")).get("articles", [])
            log(f"previous run: {len(prev)} articles")
        except Exception as e:  # noqa: BLE001
            log("cannot read previous:", e)

    prev_week = []
    pw = os.path.join(os.path.dirname(PREV), "tiles7", "index.json") if PREV else ""
    if pw and os.path.exists(pw):
        try:
            for tinfo in json.load(open(pw, encoding="utf-8"))["tiles"]:
                prev_week += json.load(open(os.path.join(os.path.dirname(pw), tinfo["id"] + ".json"), encoding="utf-8"))["articles"]
            log(f"previous week: {len(prev_week)} articles")
        except Exception as e:  # noqa: BLE001
            log("cannot read previous week:", e); prev_week = []

    cutoff = int((NOW - timedelta(hours=WINDOW_H)).timestamp())
    week_cut = int((NOW - timedelta(days=WEEK_DAYS)).timestamp())
    future = int((NOW + timedelta(hours=2)).timestamp())
    seen_u, seen_t, merged, older = set(), set(), [], []
    hist = {}                                       # articles per hour over the week (before any cap)
    # newest batches first so fresh metadata wins; curated (with snippets) first among equals
    for a in batches[2] + batches[0] + batches[1] + prev + prev_week:
        if a["ts"] < week_cut or a["ts"] > future:
            continue
        if a["ts"] < cutoff:
            uk = url_key(a["u"])
            if uk not in seen_u:
                seen_u.add(uk); older.append(a)
            continue
        uk, tk = url_key(a["u"]), title_key(a["t"]) + "|" + a["s"].lower()
        if uk in seen_u or tk in seen_t:
            continue
        seen_u.add(uk); seen_t.add(tk)
        merged.append(a)

    merged = cap_per_hour(merged, cutoff)
    # previews already found (or tried) by earlier runs stay with their article
    known_sn = {}
    for a in prev + prev_week:
        if a.get("sn") or a.get("sf") or a.get("im"):
            known_sn[url_key(a["u"])] = (a.get("sn", ""), a.get("sf", 0), a.get("im", ""))
    for a in merged + older:
        sn, sf, im = known_sn.get(url_key(a["u"]), ("", 0, ""))
        if sn and not a.get("sn"):
            a["sn"] = sn
        if sf and (a.get("sf") or 0) < sf:
            a["sf"] = sf
        if im and not a.get("im"):
            a["im"] = im
    if PREVIEW_BUDGET > 0:
        first = {url_key(a["u"]) for a in cap_per_hour(list(merged), cutoff, OVERVIEW_MAX)}
        try:
            fetch_previews(merged + older, first)
        except Exception as e:  # noqa: BLE001
            log("previews failed:", e)
    for a in merged + older:
        if not a.get("sn"):
            a.pop("sn", None)
    # the previous run's full set lives in the tiles: read them back as "prev" next time
    write_tiles(merged)
    full = merged
    # older days of the week: a fair share of every hour, WEEK_DAY_MAX a day
    week = []
    by_day = {}
    for a in older:
        by_day.setdefault((a["ts"] - week_cut) // 86400, []).append(a)
    for d, lst in by_day.items():
        week += cap_hours(lst, WEEK_DAY_MAX)
    for a in full + older:
        h = int((a["ts"] - week_cut) // 3600)
        hist[h] = hist.get(h, 0) + 1
    with open(os.path.join(OUT, "overview7.json"), "w", encoding="utf-8") as fh:   # the older days, for the world view
        json.dump({"articles": cap_hours(list(week), OVERVIEW_MAX)}, fh, ensure_ascii=False, separators=(",", ":"))
    write_tiles(week, "tiles7", extra={"hist": [hist.get(h, 0) for h in range(WEEK_DAYS * 24)],
                                       "start": week_cut, "live_from": cutoff})
    merged = cap_per_hour(list(full), cutoff, OVERVIEW_MAX)
    for a in full:
        bump("sources", a["o"]); bump("categories", a["c"]); bump("precision", str(a["pr"]))

    meta = {"generated": NOW.isoformat(), "count": len(full), "overview": len(merged), "window_h": WINDOW_H,
            "took_s": round(time.time() - t0, 1), "stats": STATS | {"errors": STATS["errors"][:60],
                                                                     "error_count": len(STATS["errors"])}}
    with open(os.path.join(OUT, "articles.json"), "w", encoding="utf-8") as fh:
        json.dump({"generated": meta["generated"], "categories": CATEGORIES, "articles": merged},
                  fh, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)
    if os.environ.get("WNM_ARCHIVE", "") == "1":
        write_archive(full)
    log(json.dumps({k: v for k, v in meta.items() if k != "stats"}))
    log("sources", STATS["sources"], "\ncategories", STATS["categories"], "\nprecision", STATS["precision"])


if __name__ == "__main__":
    main()
