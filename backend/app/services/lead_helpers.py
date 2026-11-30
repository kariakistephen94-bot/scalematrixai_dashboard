"""Small helpers shared by the campaign and email engines: email/phone parsing, website reading, web search, URL cleanup."""
import asyncio
import ipaddress
import re
import socket
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urljoin, urlparse
from zoneinfo import ZoneInfo

import httpx


EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}')

PHONE = re.compile(r'(?<!\d)(?:\+?1[\s.-]?)?\(?([2-9]\d{2})\)?[\s.-]?([2-9]\d{2})[\s.-]?(\d{4})(?!\d)')

JUNK_EMAIL = re.compile(r'(sentry|wixpress|example\.|yourdomain|domain\.com|@2x|\.(png|jpe?g|gif|webp|svg)$|noreply|no-reply)', re.I)

OWNER_AFTER = re.compile(r'\b(?i:owner|founder|co-?founder|ceo|president)\b\s*[:,\-–|]?\s*((?:[A-Z][a-z]+\.?\s){1,2}[A-Z][a-z]+)', re.UNICODE)

OWNER_BEFORE = re.compile(r'((?:[A-Z][a-z]+\s){1,2}[A-Z][a-z]+),?\s*(?:[-–|,]\s*)?(?i:owner|founder|co-?founder|ceo|president)\b')

NOT_NAME = {'Our', 'The', 'Meet', 'About', 'Contact', 'Request', 'Get', 'Free', 'Call', 'Home', 'Services', 'Cleaning', 'Commercial', 'Office', 'Privacy', 'Terms'}

def now():
    return datetime.now(ZoneInfo('UTC')).isoformat()

def clean_phone(value):
    match = PHONE.search(value or '')
    return f'({match[1]}) {match[2]}-{match[3]}' if match else None

def host_of(url):
    return (urlparse(url or '').hostname or '').lower().removeprefix('www.')

def pick_email(emails, website):
    """Prefer an address on the business's own domain, then info@/contact@-style, then anything valid."""
    emails = [e.lower().rstrip('.') for e in dict.fromkeys(emails) if not JUNK_EMAIL.search(e)]
    host = host_of(website)
    own = [e for e in emails if host and (e.split('@')[1] == host or e.split('@')[1].endswith('.' + host))]
    return (own or emails or [None])[0]

def owner_name(text):
    for pattern in (OWNER_AFTER, OWNER_BEFORE):
        for match in pattern.finditer(text or ''):
            name = match.group(1).strip()
            if not (set(name.split()) & NOT_NAME):
                return name
    return None

def score(lead):
    return (3 if lead.get('email') else 0) + (1 if lead.get('phone') else 0) + (1 if lead.get('website') else 0) + (2 if lead.get('owner') else 0) + (1 if lead.get('linkedin') else 0)

async def enrich(lead):
    """Reads the homepage plus up to two same-site contact/about pages for email, phone, owner and social links."""
    emails, texts, linkedin, facebook = [lead['email']] if lead.get('email') else [], [], None, None
    page = await website_page(lead['website']) if lead.get('website') else None
    pages = [page] if page else []
    if page:
        host = host_of(page['url'])
        wanted = [l for l in page['links'] if host_of(l) == host and re.search(r'contact|about|team|owner', urlparse(l).path, re.I)]
        for link in list(dict.fromkeys(wanted))[:2]:
            extra = await website_page(link)
            if extra:
                pages.append(extra)
    for p in pages:
        texts.append(p['text'])
        for link in p['links']:
            if link.lower().startswith('mailto:'):
                emails.append(link[7:].split('?')[0])
            elif 'linkedin.com/company/' in link.lower() and not linkedin:
                linkedin = link.split('?')[0]
            elif 'facebook.com/' in link.lower() and not facebook and '/sharer' not in link.lower():
                facebook = link.split('?')[0]
        emails += EMAIL.findall(p['text'])
    joined = ' '.join(texts)
    lead.update(email=pick_email(emails, lead.get('website')), phone=lead.get('phone') or clean_phone(joined), owner=owner_name(joined),
                linkedin=linkedin, facebook=facebook, enriched=True, enriched_at=now())
    lead['score'] = score(lead)
    return lead

def canonical_website(value):
    if not value:
        return None
    try:
        value = value.strip()
        if '://' not in value:
            value = 'https://' + value
        parsed = urlparse(value)
        host = (parsed.hostname or '').lower().removeprefix('www.')
        if parsed.scheme not in ('http','https') or parsed.username or parsed.password or parsed.port not in (None,80,443) or '.' not in host or host.endswith(('.local','.internal')):
            return None
        excluded = ('linkedin.com','x.com','twitter.com','instagram.com','tiktok.com','facebook.com','fb.com','linktr.ee','linktree.com','lnkd.in','wa.me','whatsapp.com','t.me','google.com')
        if any(host == domain or host.endswith('.' + domain) for domain in excluded):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            pass
        return value
    except (ValueError,AttributeError):
        return None

SEARCH = 'https://html.duckduckgo.com/html/'

def result_links(html):
    """Result URLs and snippets from DuckDuckGo's plain HTML page."""
    out = []
    for match in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)', html or '', re.S):
        href = match.group(1)
        if 'uddg=' in href:
            href = unquote(parse_qs(urlparse(href.replace('&amp;', '&')).query).get('uddg', [''])[0])
        snippet = re.sub(r'<[^>]+>', ' ', re.search(r'result__snippet[^>]*>(.*?)</a>', match.group(3), re.S).group(1)) if 'result__snippet' in match.group(3) else ''
        out.append({'url': href, 'title': re.sub(r'<[^>]+>', '', match.group(2)).strip(), 'snippet': re.sub(r'\s+', ' ', snippet).strip()})
    return out

async def web_search(client, query):
    try:
        response = await client.get(SEARCH, params={'q': query})
        return result_links(response.text) if response.status_code == 200 else []
    except httpx.HTTPError:
        return []

class WebsiteHTML(HTMLParser):
    def __init__(self):
        super().__init__();self.links=[];self.text=[];self.hidden=0;self.title=[];self.in_title=False
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag in ('script','style','noscript'): self.hidden+=1
        if tag=='title': self.in_title=True
        if tag=='a' and attrs.get('href'): self.links.append(attrs['href'])
    def handle_endtag(self,tag):
        if tag in ('script','style','noscript'):self.hidden=max(0,self.hidden-1)
        if tag=='title':self.in_title=False
    def handle_data(self,value):
        if not self.hidden and value.strip():self.text.append(value.strip())
        if self.in_title:self.title.append(value.strip())

async def public_url(value):
    try:
        parsed=urlparse(value);host=parsed.hostname or ''
        if parsed.scheme not in ('http','https') or parsed.username or parsed.password or parsed.port not in (None,80,443) or not host or host.endswith(('.local','.internal')):return False
        async with asyncio.timeout(4):
            addresses=await asyncio.get_running_loop().getaddrinfo(host,parsed.port or (443 if parsed.scheme=='https' else 80),type=socket.SOCK_STREAM)
        return bool(addresses) and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses)
    except (ValueError,OSError):return False

async def website_page(url):
    async with httpx.AsyncClient(timeout=15,follow_redirects=False,headers={'User-Agent':'LeadFinder/1.0'}) as client:
        for _ in range(4):
            if not await public_url(url):return None
            async with client.stream('GET',url) as response:
                if response.status_code in (301,302,303,307,308):
                    url=urljoin(url,response.headers.get('location',''));continue
                if response.status_code!=200 or 'html' not in response.headers.get('content-type','').lower():return None
                content=bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content)>1500000:return None
            parser=WebsiteHTML();parser.feed(content.decode('utf-8',errors='replace'))
            return {'url':url,'links':[urljoin(url,href) for href in parser.links],'title':' '.join(parser.title),'text':' '.join(parser.text)[:50000]}
    return None
