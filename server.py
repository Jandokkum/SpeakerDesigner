#!/usr/bin/env python3
"""SpeakerDesigner 2.7.1 Online backend (stdlib, deployable)."""
import http.server, socketserver, urllib.parse, urllib.request, urllib.error, json, re, os, socket, ipaddress, html, xml.etree.ElementTree as ET, zipfile, io
from html.parser import HTMLParser
from pathlib import Path
BASE=Path(__file__).resolve().parent
PORT=int(os.environ.get('PORT','8080'))
USER_AGENT='Mozilla/5.0 (compatible; SpeakerDesigner/2.7.1)'
MAX_BYTES=12_000_000

class DDGParser(HTMLParser):
    def __init__(self): super().__init__(); self.items=[]; self.current=None; self.capture=None; self.depth=0
    def handle_starttag(self,tag,attrs):
        a=dict(attrs); cls=a.get('class','')
        if tag=='a' and ('result__a' in cls or 'result__url' in cls):
            if self.current: self.items.append(self.current)
            self.current={'title':'','url':a.get('href',''),'snippet':''}; self.capture='title'
        elif self.current and tag in ('a','div','span') and 'result__snippet' in cls:
            self.capture='snippet'; self.depth=0
        elif self.capture=='snippet': self.depth+=1
    def handle_endtag(self,tag):
        if self.capture=='title' and tag=='a': self.capture=None
        elif self.capture=='snippet' and tag in ('div','span'):
            self.depth-=1
            if self.depth<=0: self.capture=None
    def handle_data(self,data):
        if self.current and self.capture in ('title','snippet'): self.current[self.capture]+=data
    def close(self):
        super().close()
        if self.current: self.items.append(self.current)

def validate_public_url(url):
    u=urllib.parse.urlparse(url)
    if u.scheme not in ('http','https') or not u.hostname: raise ValueError('Alleen openbare http(s)-URL’s zijn toegestaan.')
    if u.username or u.password: raise ValueError('URL’s met login-gegevens zijn niet toegestaan.')
    try:
        ips=socket.getaddrinfo(u.hostname,None)
        for info in ips:
            ip=ipaddress.ip_address(info[4][0])
            if not ip.is_global: raise ValueError('URL naar een lokaal/privé netwerk geblokkeerd.')
    except socket.gaierror: raise ValueError('Hostnaam niet bereikbaar.')
    return u

class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        validate_public_url(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)
OPENER=urllib.request.build_opener(SafeRedirect())
def fetch_url(url,max_bytes=MAX_BYTES):
    validate_public_url(url)
    req=urllib.request.Request(url,headers={'User-Agent':USER_AGENT})
    with OPENER.open(req,timeout=18) as r:
        ct=r.headers.get('Content-Type','').lower(); data=r.read(max_bytes+1)
        if len(data)>max_bytes: raise ValueError('Bestand te groot voor import (limiet 12 MB).')
        return ct,data

def search(query):
    q=urllib.parse.quote(query+' loudspeaker driver T/S parameters datasheet')
    url='https://html.duckduckgo.com/html/?q='+q
    req=urllib.request.Request(url,headers={'User-Agent':USER_AGENT})
    with OPENER.open(req,timeout=20) as r: raw=r.read(3_000_000).decode('utf-8','replace')
    parser=DDGParser(); parser.feed(raw); parser.close(); out=[]
    for x in parser.items:
        link=x.get('url','').strip()
        if 'duckduckgo.com/l/' in link:
            try: link=urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get('uddg',[link])[0]
            except Exception: pass
        title=re.sub(r'\s+',' ',x.get('title','')).strip(); snip=re.sub(r'\s+',' ',x.get('snippet','')).strip()
        if link and title and link not in [z['url'] for z in out]:
            out.append({'title':title,'url':link,'snippet':snip,'is_pdf':link.lower().endswith('.pdf') or 'pdf' in title.lower()})
    return out[:12]

def _query_model_tokens(query):
    """Return distinctive alphanumeric model identifiers, excluding brand-only words."""
    words = re.findall(r'[A-Za-z0-9]+', query or '')
    tokens = []
    for word in words:
        # Model identifiers contain both letters and digits; e.g. A26RE4, H1411.
        if len(word) >= 4 and re.search(r'[A-Za-z]', word) and re.search(r'\d', word):
            tokens.append(word.lower())
    # Also normalize spaced model names such as "CAT 378" to "cat378".
    for left, right in zip(words, words[1:]):
        if re.fullmatch(r'[A-Za-z]{2,}', left) and re.fullmatch(r'\d{2,}', right):
            tokens.append((left + right).lower())
    return list(dict.fromkeys(tokens))


def _model_token_matches(text, token):
    """Match a model ID as a whole identifier, allowing spaces or punctuation between parts."""
    parts = re.findall(r'[a-z]+|[0-9]+', token.lower())
    if not parts:
        return False
    pattern = r'(?<![a-z0-9])' + r'[\W_]*'.join(re.escape(part) for part in parts) + r'(?![a-z0-9])'
    return bool(re.search(pattern, (text or '').lower()))


def _clean_search_result(title, link, snippet, seen, out, model_tokens):
    """Classify measurement sources separately from confirmed model matches."""
    title = re.sub(r'\s+', ' ', html.unescape(title or '')).strip()
    link = html.unescape((link or '').strip())
    snippet = re.sub(r'\s+', ' ', html.unescape(snippet or '')).strip()
    if not link or not title or link in seen:
        return
    try:
        u = urllib.parse.urlparse(link)
        if u.scheme not in ('http', 'https') or not u.hostname:
            return
    except Exception:
        return

    searchable = title + ' ' + snippet + ' ' + u.path + ' ' + u.netloc
    matched_tokens = [token for token in model_tokens if _model_token_matches(searchable, token)]

    path = u.path.lower()
    ext = Path(path).suffix
    words = (title + ' ' + snippet + ' ' + path).lower()
    has_frd = bool(re.search(r'\bfrd\b', words)) or ext == '.frd'
    has_zma = bool(re.search(r'\bzma\b', words)) or ext == '.zma'
    is_zip = ext == '.zip'
    measurement_terms = ('measurement', 'measured', 'frequency response', 'impedance',
                         'response curve', 'raw response', 'meetgegevens', 'meetdata')

    if ext == '.frd':
        kind, confidence = 'FRD', 'direct'
    elif ext == '.zma':
        kind, confidence = 'ZMA', 'direct'
    elif is_zip and (has_frd or has_zma):
        kind, confidence = ('FRD/ZMA-archief' if has_frd and has_zma else ('FRD-archief' if has_frd else 'ZMA-archief')), 'archive'
    elif has_frd or has_zma:
        kind, confidence = ('FRD/ZMA-bron' if has_frd and has_zma else ('FRD-bron' if has_frd else 'ZMA-bron')), 'source'
    elif is_zip and any(t in words for t in ('cat378', 'a26re4', 'measurement', 'frd', 'zma')):
        kind, confidence = 'Meetbestanden-archief', 'archive_candidate'
    elif any(term in words for term in measurement_terms):
        kind, confidence = 'Meetpagina', 'page_candidate'
    elif any(term in words for term in ('speaker', 'loudspeaker', 'driver', 'woofer', 'tweeter')) and model_tokens:
        kind, confidence = 'Mogelijke meetbron', 'unverified_candidate'
    else:
        return

    if model_tokens and not matched_tokens:
        confidence = 'unverified_candidate'
        kind = 'Mogelijke meetbron'
    seen.add(link)
    out.append({'title': title, 'url': link, 'snippet': snippet,
                'type': kind, 'direct_file': ext in ('.frd', '.zma'),
                'archive': is_zip, 'confidence': confidence,
                'model_match': bool(matched_tokens),
                'matched_model_tokens': matched_tokens})

def _measurement_search_bing(query):
    """Bing RSS with exact-file and broader measurement-page queries."""
    model_tokens = _query_model_tokens(query)
    if not model_tokens:
        raise ValueError('Geen herkenbaar typenummer in de zoekopdracht. Vul merk én model in.')
    model_phrase = ' OR '.join('"' + token + '"' for token in model_tokens)
    query_variants = [
        f'({model_phrase}) (FRD OR ZMA OR ZIP) (file OR download OR measurement)',
        f'({model_phrase}) (frequency response OR impedance OR measured OR measurement)',
        f'({model_phrase}) loudspeaker driver measurement data'
    ]
    out, seen, errors = [], set(), []
    for terms in query_variants:
        url = 'https://www.bing.com/search?format=rss&q=' + urllib.parse.quote(terms)
        req = urllib.request.Request(url, headers={
            'User-Agent': USER_AGENT,
            'Accept': 'application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8'
        })
        try:
            with OPENER.open(req, timeout=9) as r:
                raw = r.read(1_500_000)
            root = ET.fromstring(raw)
            for item in root.findall('.//item'):
                _clean_search_result(item.findtext('title', ''), item.findtext('link', ''),
                                     item.findtext('description', ''), seen, out, model_tokens)
        except Exception as e:
            errors.append(str(e))
    if not out:
        raise RuntimeError('Geen bruikbare modelgerelateerde meetbronnen gevonden.' +
                           ((' ' + '; '.join(errors[:2])) if errors else ''))
    # Direct measurement files and archives first, then measurement pages.
    rank = {'direct': 0, 'archive': 1, 'source': 2, 'archive_candidate': 3, 'page_candidate': 4}
    out.sort(key=lambda x: rank.get(x['confidence'], 9))
    return out[:20]

def _measurement_search_ddg(query):
    """Fallback provider. Kept separate so a DDG timeout cannot block Bing."""
    terms = query + ' loudspeaker driver measurement frequency response impedance FRD ZMA ZIP download'
    url = 'https://html.duckduckgo.com/html/?q=' + urllib.parse.quote(terms)
    req = urllib.request.Request(url, headers={
        'User-Agent': USER_AGENT,
        'Accept': 'text/html,application/xhtml+xml'
    })
    with OPENER.open(req, timeout=8) as r:
        raw = r.read(2_000_000).decode('utf-8', 'replace')
    if any(x in raw.lower() for x in ('captcha', 'anomaly detected', 'bots use duckduckgo')):
        raise RuntimeError('DuckDuckGo blokkeert automatisch zoeken (captcha).')
    parser = DDGParser()
    parser.feed(raw)
    parser.close()
    out, seen = [], set()
    model_tokens = _query_model_tokens(query)
    for item in parser.items:
        link = (item.get('url') or '').strip()
        if 'duckduckgo.com/l/' in link:
            link = urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get('uddg', [link])[0]
        _clean_search_result(item.get('title', ''), link, item.get('snippet', ''), seen, out, model_tokens)
    if not out:
        raise RuntimeError('DuckDuckGo gaf geen modelgerelateerde meetbronnen terug.')
    return out[:15]


def _measurement_search_brave(query):
    """Official Brave Search API. Activated only when an API key is configured."""
    api_key = os.environ.get('BRAVE_SEARCH_API_KEY', '').strip()
    if not api_key:
        raise RuntimeError('Brave API-key niet ingesteld.')
    model_tokens = _query_model_tokens(query)
    if not model_tokens:
        raise ValueError('Geen herkenbaar typenummer in de zoekopdracht. Vul merk én model in.')
    terms = query + ' loudspeaker driver FRD ZMA frequency response impedance measurement'
    url = 'https://api.search.brave.com/res/v1/web/search?q=' + urllib.parse.quote(terms) + '&count=20'
    req = urllib.request.Request(url, headers={
        'Accept': 'application/json',
        'X-Subscription-Token': api_key,
        'User-Agent': USER_AGENT
    })
    with urllib.request.urlopen(req, timeout=7) as r:
        payload = json.loads(r.read(2_000_000).decode('utf-8', 'replace'))
    out, seen = [], set()
    for item in payload.get('web', {}).get('results', []):
        _clean_search_result(item.get('title', ''), item.get('url', ''),
                             item.get('description', ''), seen, out, model_tokens)
    if not out:
        raise RuntimeError('Brave gaf geen bruikbare meetbronnen terug.')
    return out[:20]



def _measurement_search_tavily(query):
    """Search the web through Tavily; the API key remains server-side."""
    api_key = os.environ.get('TAVILY_API_KEY', '').strip()
    if not api_key:
        raise RuntimeError('Tavily API-key niet ingesteld.')
    model_tokens = _query_model_tokens(query)
    if not model_tokens:
        raise ValueError('Geen herkenbaar typenummer in de zoekopdracht. Vul merk én model in.')

    terms = query + ' loudspeaker driver FRD ZMA frequency response impedance measurement download'
    payload = json.dumps({
        'api_key': api_key,
        'query': terms,
        'search_depth': 'basic',
        'topic': 'general',
        'max_results': 20,
        'include_answer': False,
        'include_raw_content': False
    }).encode('utf-8')
    req = urllib.request.Request(
        'https://api.tavily.com/search',
        data=payload,
        headers={
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'User-Agent': USER_AGENT
        },
        method='POST'
    )
    with urllib.request.urlopen(req, timeout=9) as response:
        payload = json.loads(response.read(2_000_000).decode('utf-8', 'replace'))

    out, seen = [], set()
    for item in payload.get('results', []):
        candidate = []
        _clean_search_result(
            item.get('title', ''),
            item.get('url', ''),
            item.get('content', ''),
            set(), candidate, model_tokens
        )
        # Tavily results must explicitly match at least one model token.
        # This prevents unrelated speaker pages from being presented as matches.
        if candidate and candidate[0].get('model_match') and candidate[0]['url'] not in seen:
            seen.add(candidate[0]['url'])
            out.append(candidate[0])
    if not out:
        raise RuntimeError('Tavily gaf geen resultaten met een herkenbare modelmatch terug.')
    rank = {'direct': 0, 'archive': 1, 'source': 2, 'archive_candidate': 3,
            'page_candidate': 4, 'unverified_candidate': 5}
    out.sort(key=lambda x: (rank.get(x['confidence'], 9), not x.get('model_match', False)))
    return out[:20]


def measurement_search(query):
    """Run available providers concurrently; a slow or blocked engine cannot stall the search."""
    from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FuturesTimeout
    errors = []
    providers = []
    if os.environ.get('TAVILY_API_KEY', '').strip():
        providers.append(('Tavily Search API', _measurement_search_tavily))
    if os.environ.get('BRAVE_SEARCH_API_KEY', '').strip():
        providers.append(('Brave Search API', _measurement_search_brave))
    providers.extend([
        ('Bing RSS', _measurement_search_bing),
        ('DuckDuckGo', _measurement_search_ddg)
    ])
    merged, seen, used = [], set(), []
    pool = ThreadPoolExecutor(max_workers=len(providers))
    futures = {pool.submit(fn, query): name for name, fn in providers}
    try:
        for future in as_completed(futures, timeout=12):
            name = futures[future]
            try:
                results = future.result()
                used.append(name)
                for item in results:
                    if item['url'] not in seen:
                        seen.add(item['url'])
                        merged.append(item)
            except Exception as exc:
                errors.append(name + ': ' + str(exc))
    except FuturesTimeout:
        errors.append('Zoekdeadline van 12 seconden bereikt.')
    finally:
        for future in futures:
            future.cancel()
        pool.shutdown(wait=False, cancel_futures=True)
    if not merged:
        raise RuntimeError('Alle zoekdiensten zijn mislukt. ' + ' | '.join(errors[:3]))
    rank = {'direct': 0, 'archive': 1, 'source': 2, 'archive_candidate': 3,
            'page_candidate': 4, 'unverified_candidate': 5}
    merged.sort(key=lambda x: (rank.get(x['confidence'], 9), not x.get('model_match', False)))
    return {
        'results': merged[:25],
        'provider': ' + '.join(used),
        'fallback_used': len(used) > 1 or (used and used[0] != 'Tavily Search API'),
        'provider_errors': errors[:3],
        'note': 'Resultaten zonder expliciete modelmatch zijn als mogelijke bron gemarkeerd; controleer het typenummer vóór import.',
        'tavily_configured': bool(os.environ.get('TAVILY_API_KEY', '').strip())
    }


def parse_measurement_text(data, url):
    """Strictly validate FRD/ZMA text; preserve source rows and never guess a format."""
    text = data.decode('utf-8-sig', 'replace')
    ext = Path(urllib.parse.urlparse(url).path).suffix.lower()
    hint = 'FRD' if ext == '.frd' else ('ZMA' if ext == '.zma' else '')
    if not hint:
        raise ValueError('Bestandsextensie is niet .frd of .zma; formaat wordt niet geraden.')
    rows = []
    skipped = 0
    previous_frequency = 0.0
    for line_no, original in enumerate(text.splitlines(), 1):
        line = original.strip()
        if not line or line.startswith(('#', '*', ';', '//', '!')):
            skipped += 1
            continue
        # Accept whitespace/comma-separated dot-decimal data and semicolon-separated
        # decimal-comma data. A semicolon is unambiguous as the column separator.
        if ';' in line:
            fields = [part.strip().replace(',', '.') for part in line.split(';')]
        elif ',' in line and not re.search(r'\d,\d', line):
            fields = [part.strip() for part in line.split(',')]
        else:
            fields = re.split(r'\s+', line)
        if len(fields) < 2:
            skipped += 1
            continue
        try:
            nums = [float(value) for value in fields]
        except ValueError:
            # Header/comment lines are allowed, but a partly numeric row is not.
            if re.match(r'^[+\-]?(?:\d|\.)', line):
                raise ValueError(f'Ongeldige numerieke rij op regel {line_no}.')
            skipped += 1
            continue
        if len(nums) not in ((2, 3) if hint == 'FRD' else (3,)):
            raise ValueError(f'{hint}: verwachtte {"2 of 3" if hint == "FRD" else "3"} kolommen op regel {line_no}; gevonden {len(nums)}.')
        if not all(__import__('math').isfinite(v) for v in nums):
            raise ValueError(f'Niet-eindige waarde op regel {line_no}.')
        frequency = nums[0]
        if frequency <= previous_frequency:
            raise ValueError(f'Frequenties moeten strikt oplopen; fout op regel {line_no} ({frequency:g} Hz).')
        if frequency > 1_000_000:
            raise ValueError(f'Onwaarschijnlijke frequentie op regel {line_no}.')
        if hint == 'FRD':
            if not -100.0 <= nums[1] <= 200.0:
                raise ValueError(f'FRD-niveau buiten plausibel bereik op regel {line_no}.')
            if len(nums) == 3 and not -720.0 <= nums[2] <= 720.0:
                raise ValueError(f'FRD-fase buiten plausibel bereik op regel {line_no}.')
        else:
            if nums[1] <= 0:
                raise ValueError(f'ZMA-impedantie moet positief zijn op regel {line_no}.')
            if nums[1] > 1_000_000 or not -720.0 <= nums[2] <= 720.0:
                raise ValueError(f'ZMA-waarde buiten plausibel bereik op regel {line_no}.')
        rows.append({'line': line_no, 'values': nums})
        previous_frequency = frequency
        if len(rows) > 20000:
            raise ValueError('Meetbestand bevat meer dan 20.000 meetpunten.')
    if len(rows) < 5:
        raise ValueError(f'{hint}: minimaal 5 geldige meetpunten vereist; gevonden {len(rows)}.')
    return {
        'format_hint': hint, 'point_count': len(rows), 'rows': rows,
        'raw_text': text[:500000], 'truncated': len(text) > 500000,
        'skipped_lines': skipped, 'validation': 'strict-v1'
    }


def parse_measurement_zip(data):
    """Validate ZIP members independently; preserve valid FRD/ZMA files and report rejects."""
    files, rejected_files = [], []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            candidates = [
                info for info in archive.infolist()
                if not info.is_dir() and Path(info.filename).suffix.lower() in ('.frd', '.zma')
            ]
            candidates.sort(key=lambda info: (
                0 if Path(info.filename).suffix.lower() == '.frd' else 1,
                len(info.filename)
            ))
            if not candidates:
                raise ValueError('ZIP-archief bevat geen FRD- of ZMA-bestand.')
            if len(candidates) > 20:
                raise ValueError('ZIP bevat meer dan 20 mogelijke meetbestanden.')
            if sum(info.file_size for info in candidates) > 25_000_000:
                raise ValueError('ZIP bevat te veel of te grote meetbestanden.')

            # Duplicate paths are ambiguous when reading by filename; reject each duplicate.
            name_counts = {}
            for info in candidates:
                name_counts[info.filename] = name_counts.get(info.filename, 0) + 1

            for info in candidates:
                name = info.filename
                if name_counts[name] > 1:
                    rejected_files.append({'name': name, 'reason': 'Dubbele bestandsnaam in ZIP; bestand overgeslagen.'})
                    continue
                if info.flag_bits & 0x1:
                    rejected_files.append({'name': name, 'reason': 'Versleuteld ZIP-bestand wordt niet ondersteund.'})
                    continue
                if info.file_size > 5_000_000:
                    rejected_files.append({'name': name, 'reason': 'Meetbestand groter dan 5 MB.'})
                    continue
                if info.file_size and info.compress_size == 0:
                    rejected_files.append({'name': name, 'reason': 'Ongeldige ZIP-compressiegrootte.'})
                    continue
                if info.compress_size and info.file_size / info.compress_size > 200:
                    rejected_files.append({'name': name, 'reason': 'Verdachte compressieverhouding; bestand overgeslagen.'})
                    continue
                try:
                    with archive.open(info, 'r') as member:
                        payload = member.read(5_000_001)
                    if len(payload) > 5_000_000:
                        raise ValueError('Meetbestand groter dan 5 MB.')
                    parsed = parse_measurement_text(payload, name)
                    files.append({
                        'name': name, 'format': parsed['format_hint'],
                        'point_count': parsed['point_count'], 'bytes': len(payload),
                        'frequency_min': min(row['values'][0] for row in parsed['rows']),
                        'frequency_max': max(row['values'][0] for row in parsed['rows']),
                        'rows': parsed['rows'], 'raw_text': parsed['raw_text']
                    })
                except (ValueError, RuntimeError, NotImplementedError, zipfile.BadZipFile) as exc:
                    rejected_files.append({'name': name, 'reason': str(exc)[:240]})
    except zipfile.BadZipFile as exc:
        raise ValueError('De link lijkt een ZIP-archief, maar het bestand is beschadigd of ongeldig.') from exc

    return {
        'files': files,
        'rejected_files': rejected_files,
        'archive_summary': {
            'candidate_count': len(candidates),
            'imported_count': len(files),
            'rejected_count': len(rejected_files)
        }
    }

def html_text(data):
    raw=data.decode('utf-8','replace'); raw=re.sub(r'(?is)<script.*?</script>|<style.*?</style>', ' ', raw); raw=re.sub(r'(?is)<[^>]+>', ' ', raw)
    return html.unescape(re.sub(r'\s+',' ',raw))[:120000]
def pdf_text(data):
    try:
        import fitz
        doc=fitz.open(stream=data,filetype='pdf')
        return '\n'.join(p.get_text() for p in doc)[:200000]
    except Exception as e: raise RuntimeError('PDF uitlezen mislukt; server-dependency PyMuPDF ontbreekt mogelijk. '+str(e))

class MeasurementLinkParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.links=[]; self.current=None
    def handle_starttag(self,tag,attrs):
        if tag.lower()=='a':
            href=dict(attrs).get('href','').strip()
            if href: self.current={'href':href,'text':''}; self.links.append(self.current)
    def handle_data(self,data):
        if self.current: self.current['text']+=data
    def handle_endtag(self,tag):
        if tag.lower()=='a': self.current=None

def discover_measurement_links(page_url):
    validate_public_url(page_url)
    ct,data=fetch_url(page_url,max_bytes=4_000_000)
    if not ('html' in ct or re.search(br'(?is)<!doctype\\s+html|<html',data[:1000])):
        raise ValueError('De bron is geen HTML-webpagina.')
    raw=data.decode('utf-8','replace')
    m=re.search(r'(?is)<title[^>]*>(.*?)</title>',raw)
    title=re.sub(r'\\s+',' ',html.unescape(re.sub(r'(?is)<.*?>',' ',m.group(1)))).strip() if m else ''
    parser=MeasurementLinkParser(); parser.feed(raw); parser.close()
    out=[]; seen=set()
    for item in parser.links:
        absolute=urllib.parse.urljoin(page_url,html.unescape(item['href']))
        u=urllib.parse.urlparse(absolute); path=u.path.lower()
        label=re.sub(r'\\s+',' ',html.unescape(item['text'])).strip()
        ext=Path(path).suffix.lower()
        attachment='/attachments/' in path or 'attachment' in path
        named=bool(re.search(r'(?i)\\b(frd|zma|zip)\\b',label+' '+path))
        if ext not in ('.frd','.zma','.zip') and not (attachment and named): continue
        if absolute in seen: continue
        try: validate_public_url(absolute)
        except Exception: continue
        seen.add(absolute)
        kind=ext[1:].upper() if ext in ('.frd','.zma') else ('ZIP' if ext=='.zip' else 'Bijlage')
        out.append({'name':label or Path(path).name or 'Meetbestand','url':absolute,
                    'format':kind,'direct_file':ext in ('.frd','.zma'),'source_page':page_url})
    return {'page_url':page_url,'page_title':title,'links':out[:40],'link_count':min(len(out),40)}

class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self,*args,**kwargs): super().__init__(*args,directory=str(BASE),**kwargs)
    def _json(self,obj,status=200):
        b=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p=urllib.parse.urlparse(self.path)
        if p.path=='/api/health': return self._json({'ok':True,'service':'SpeakerDesigner Online API','version':'2.7.1-online'})
        if p.path=='/api/search':
            q=urllib.parse.parse_qs(p.query).get('q',[''])[0].strip()
            if not q: return self._json({'error':'Vul merk en model in.'},400)
            if len(q)>160: return self._json({'error':'Zoekterm is te lang.'},400)
            try: return self._json({'results':search(q)})
            except Exception as e: return self._json({'error':'Online zoeken is mislukt: '+str(e)},502)
        if p.path=='/api/measurement-search':
            q=urllib.parse.parse_qs(p.query).get('q',[''])[0].strip()
            if not q: return self._json({'error':'Vul merk en typenummer in.'},400)
            if len(q)>160: return self._json({'error':'Zoekterm is te lang.'},400)
            try: return self._json(measurement_search(q))
            except Exception as e: return self._json({'error':'Zoeken naar meetbestanden is mislukt: '+str(e)},502)
        if p.path=='/api/measurement-links':
            url=urllib.parse.parse_qs(p.query).get('url',[''])[0]
            try:
                if not url: return self._json({'error':'Geef een bronpagina-URL op.'},400)
                return self._json(discover_measurement_links(url))
            except Exception as e: return self._json({'error':'Meetlinks zoeken mislukt: '+str(e)},502)
        if p.path=='/api/measurement-fetch':
            url=urllib.parse.parse_qs(p.query).get('url',[''])[0]
            try:
                validate_public_url(url)
                ct,data=fetch_url(url)
                if b'%PDF' in data[:2048] or 'pdf' in ct:
                    return self._json({'error':'Dit is een PDF en geen direct meetbestand. Zoek naar het oorspronkelijke FRD/ZMA-bestand.'},400)
                if 'html' in ct or data[:100].lstrip().lower().find(b'<html')>=0 or data[:100].lstrip().lower().startswith(b'<!doctype html'):
                    return self._json({'error':'De gevonden link is een webpagina, geen direct meetbestand. Kies een directe FRD/ZMA-link.'},400)
                source_url=url
                files=[]
                is_zip=data.startswith(b'PK\\x03\\x04') or 'zip' in ct or urllib.parse.urlparse(url).path.lower().endswith('.zip')
                if is_zip:
                    try:
                        archive_result = parse_measurement_zip(data)
                    except ValueError as exc:
                        return self._json({'error':str(exc)},422)
                    if not archive_result['files']:
                        return self._json({
                            'error':'Geen bruikbare FRD/ZMA-meetbestanden in het ZIP-archief.',
                            'rejected_files':archive_result['rejected_files'],
                            'archive_summary':archive_result['archive_summary']
                        },422)
                    files = archive_result['files']
                    first = files[0]
                    return self._json({
                        'format_hint':first['format'],'point_count':first['point_count'],
                        'rows':first['rows'],'raw_text':first['raw_text'],'bytes':first['bytes'],
                        'content_type':ct,'source_url':source_url,'archive_member':first['name'],
                        'files':files,'rejected_files':archive_result['rejected_files'],
                        'archive_summary':archive_result['archive_summary']
                    })
                try:
                    result=parse_measurement_text(data,url)
                except ValueError as exc:
                    return self._json({'error':'Meetbestand afgekeurd: '+str(exc),
                        'source_url':source_url,'validation':'strict-v1'},422)
                if result['point_count']<5:
                    return self._json({'error':'Minder dan vijf geldige meetpunten gevonden; bestand afgekeurd.'},422)
                result.update({'bytes':len(data),'content_type':ct,'source_url':source_url,
                    'archive_member':None,'files':[{'name':Path(urllib.parse.urlparse(url).path).name,
                    'format':result['format_hint'],'point_count':result['point_count'],'bytes':len(data),
                    'rows':result['rows'],'raw_text':result['raw_text']}]})
                return self._json(result)
            except Exception as e: return self._json({'error':'Meetbestand ophalen mislukt: '+str(e)},502)
        if p.path=='/api/pdf':
            url=urllib.parse.parse_qs(p.query).get('url',[''])[0]
            try:
                ct,data=fetch_url(url)
                if b'%PDF' in data[:2048]: textout=pdf_text(data)
                elif 'html' in ct or data[:100].lower().find(b'<html')>=0: textout=html_text(data)
                else: return self._json({'error':'Bron is geen PDF of HTML.'},400)
                return self._json({'text':textout,'bytes':len(data),'content_type':ct})
            except Exception as e: return self._json({'error':str(e)},502)
        if p.path in ('/','/index.html'):
            self.path='/index.html'
        return super().do_GET()
    def log_message(self,fmt,*args): print('[SpeakerDesigner Online]',fmt%args)
class Server(socketserver.ThreadingMixIn,http.server.HTTPServer):
    daemon_threads=True; allow_reuse_address=True
if __name__=='__main__':
    with Server(('0.0.0.0',PORT),Handler) as server:
        print(f'SpeakerDesigner Online 2.7.1 listening on 0.0.0.0:{PORT}',flush=True); server.serve_forever()
