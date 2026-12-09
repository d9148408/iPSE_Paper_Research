"""PDF article evidence. Run as a bounded subprocess; never alter original bytes."""
import json
from math import ceil
from pathlib import Path
import re
import sys
import unicodedata
from io import BytesIO

from pypdf import PdfReader, filters
from pypdf.errors import PdfReadError
from pypdf.generic import DictionaryObject, IndirectObject
from research_records import normalize_text
from research_identifiers import normalize_doi


# Text extraction can glue the next printed word to a DOI ("...-0Received").
_GLUED_WORD = re.compile(r'(?<=[0-9a-z)\]])(?:Received|Accepted|Published|Revised|Available|Abstract|'
                         r'Keywords|Introduction|Citation|Copyright|Article|Open|Edited|Correspondence)\b.*$')
_CLOSERS = {')': '(', ']': '[', '}': '{', '>': '<', '⟩': '⟨', '〉': '〈'}


def doi_evidence_token(value, expected=''):
    """Keep DOI punctuation; remove only presentation marks at the token edge."""
    raw = str(value).translate({0x2010: '-', 0x2011: '-'})
    # Springer journal layouts carry a hidden running mark that text extraction
    # glues to the printed DOI.
    springer = lambda text: re.sub(r'\(0123456789\(\)\.,-vol.*$', '', normalize_doi(text), flags=re.I)
    # A known exact DOI may itself contain such a word; keep it whole.
    if expected and springer(raw) == expected:
        return expected
    value = springer(_GLUED_WORD.sub('', raw))
    # A known exact DOI can itself end in punctuation. Never strip its suffix.
    while value and value != expected:
        end = value[-1]
        if end in '.,;\"\'”’»›':
            value = value[:-1]
        elif end in _CLOSERS and value.count(end) > value.count(_CLOSERS[end]):
            value = value[:-1]
        else:
            break
    return value


def joined_doi_lines(text):
    """Rejoin a DOI that a line break split after '.', '/', '-' or '_'.

    Works on the last word of each line, so its cost stays linear in the text.
    """
    out = []
    for line in text.split('\n'):
        if out:
            previous = out[-1].rstrip(' \t')
            last = previous.rsplit(None, 1)[-1] if previous.strip() else ''
            following = line.lstrip(' \t')
            if (last[-1:] in ('.', '/', '-', '_', '‐') and re.match(r'[\w(]', following)
                    and re.search(r'10\.\d{4,9}/', last)):
                out[-1] = previous + following
                continue
        out.append(line)
    return '\n'.join(out)


def _cut_doi(value, wanted):
    """Is value the expected DOI cut at a line break? Sibling DOIs such as
    "..._1" and "..._12" are prefixes too, so the cut must touch a separator."""
    return (len(value) > 8 and len(value) < len(wanted) and wanted.startswith(value)
            and (value[-1] in './-_' or wanted[len(value)] in './-_'))


def doi_tokens(text, expected=''):
    """DOIs as printed and as rejoined across a line break.

    A DOI may itself end in '.', so a rejoined form is only extra positive
    evidence; it never replaces the printed one.
    """
    found = re.findall(r'10\.\d{4,9}/[^\s|]+', text, re.I)
    found += re.findall(r'10\.\d{4,9}/[^\s|]+', joined_doi_lines(text), re.I)
    return list(dict.fromkeys(doi_evidence_token(value, expected) for value in found))


def article_text(text):
    """Exclude a recognized bibliography and its continuation on later pages."""
    heading = re.search(
        r'^\s*(?:(?:\d+(?:\.\d+)*|[IVX]+)[.)]?\s+)?'
        r'(?:references(?:\s+and\s+notes)?|bibliography|literature cited|參考文獻|参考文献|引用文献|참고문헌'
        r'|r[ée]f[ée]rences(?:\s+bibliographiques)?|bibliographie|bibliograf[íi]a|literatur(?:verzeichnis)?'
        r'|referencias(?:\s+bibliogr[áa]ficas)?|refer[êe]ncias(?:\s+bibliogr[áa]ficas)?|riferimenti\s+bibliografici)'
        r'\s*[:.]?\s*$',
        text, re.I | re.M)
    return text[:heading.start()] if heading else text


def primary_doi_evidence(first, expected='', publication_names=()):
    """Recognize DOI publication headers without treating prose citations as headers."""
    found = []
    known_names = {normalize_text(name) for name in publication_names if isinstance(name, str)} - {'', 'n a', 'unknown'}
    before_body = True
    # A header DOI cut by a line break is a prefix of the expected one, which
    # article_evidence does not count as a conflict; rejoining could glue the
    # next line's first word to a DOI that ends in '.'.
    for line in article_text(first)[:3000].splitlines():
        if re.match(r'^\s*(?:(?:\d+(?:\.\d+)*|[IVX]+)[.)]?\s+)?'
                    r'(?:abstract|introduction|background|keywords|methods|materials and methods|'
                    r'results|discussion|conclusions?)\s*(?::.*|\.?)\s*$', line, re.I):
            before_body = False
        match = re.search(r'(?:\bdoi\s*:\s*|https?://(?:dx\.)?doi\.org/)(10\.\d{4,9}/[^\s|]+)', line, re.I)
        if not match:
            continue
        raw_prefix = line[:match.start()]
        prefix = raw_prefix.strip(' |;\t')
        # A bare DOI line is a header only before a recognized body section:
        # line wrapping can leave a prose citation alone on the following line.
        # Explicit publication labels remain recognizable independently.
        header = (before_body and not prefix) or bool(re.fullmatch(
            r'(?:(?:research|original|review|journal)\s+article|article|review|'
            r'published(?:\s+online)?[^.!?]*|accepted[^.!?]*|'
            r'(?:e?issn|volume|vol\.|issue|journal)\b[^!?]*)', prefix, re.I))
        # A supplied venue can identify a journal-name banner without guessing
        # that arbitrary prose before a DOI is a publication header.
        header = header or bool(before_body and raw_prefix.rstrip().endswith('|')
                                and normalize_text(raw_prefix.rstrip()[:-1]) in known_names)
        if header:
            found.append(doi_evidence_token(match.group(1), expected))
    return list(dict.fromkeys(found))


_SUPPLEMENT_NOUN = (r'(?:information|materials?|data(?:\s*sets?)?|appendix|appendices|methods?|figures?|'
                    r'figs?\.?|tables?|notes?|texts?|files?|movies?|videos?|results|discussion|references|'
                    r'digital\s+content)')
_SUPPLEMENT_HEADING = re.compile(
    r'(?:(?:S\d+\s+)?(?:(?i:electronic\s+)?(?:S(?i:upporting|upplementary|upplemental))|'
    r'(?i:electronic)\s+(?i:supporting|supplementary|supplemental))'
    r'(?i:\s+(?:online\s+content|(?:online\s+)?' + _SUPPLEMENT_NOUN +
    r'(?:\s*(?:,|and|&)\s*' + _SUPPLEMENT_NOUN + r')*)(?:\s*\((?:esi|si|sm)\))?)'
    # Labels of journals that name a supplement by its kind and number.
    r'|(?i:online\s+resource)|Online\s+(?i:appendix|supplement|data\s+supplement)|Additional\s+(?i:files?)\s+\d+'
    r'|Data\s+(?i:supplement)|Web\s+(?i:appendix)'
    # Longer words first: "S1 Dataset" must not stop at "Data".
    r'|S\d+\s+(?i:Appendix|Text|Figure|Figs?|Table|File|Dataset|Data|Movie|Video|Methods)'
    r'|SI\s+(?i:appendix)|Appendix\s+S\d+|ESM\s*\d+|Extended\s+Data)(?P<rest>.*)')
# The long-standing supplement headings; other labels count only near the top
# of page 1, since pages without an Abstract heading are scanned into the body.
_BROAD_HEADING = re.compile(
    r'(?:S\d+\s+)?(?:electronic\s+)?(?:supporting|supplementary|supplemental)\s+(?:online\s+)?'
    r'(?:information|materials?|data|appendix)(?:\s*\((?:esi|si|sm)\))?|online\s+resource', re.I)
_TOP_LINES = 12
_BODY_HEADING = re.compile(
    r'(?:(?:\d+(?:\.\d+)*|[IVX]+)[.)]?\s+)?(?:abstract|introduction|background)\s*(?:[:—–-].*|\.?)'
    # Elsevier letter-spaces these two headings.
    r'|a b s t r a c t|a r t i c l e\s+i n f o', re.I)
# "Supplementary data are available at ..." is a statement in the article itself.
_AVAILABILITY = re.compile(
    r'\b(?:is|are|can\s+be|may\s+be|will\s+be)\b[^.]{0,80}?'
    r'\b(?:available|found|accessed|obtained|downloaded|given|provided|viewed|free|online|www)\b'
    r'|\bavailable\s+(?:at|online|on|from|free)\b'
    r'|\bsee\b[^.]{0,40}?(?:https?://|www\.|doi)'
    # A link points to material held elsewhere.
    r'|https?://|\bwww\.', re.I)
_ABOUT_THIS_ARTICLE = re.compile(
    r'\s*(?:for|to|of)\s+(?:this|the)\s+(?:article|paper|communication|work|manuscript|publication)\b'
    r'.{0,120}?\b(?:is|are|can|may|will|has|have)\b', re.I)


_NOTICE_HEADING = re.compile(
    r'(?:(?:author|publisher)(?:\s*[\'’]s)?\s+correction|correction|erratum|corrigendum|addendum|'
    r'retraction(?:\s+note)?|(?:editorial\s+)?expression\s+of\s+concern)(?:\s+(?:to|of|for))?\s*(?::.*)?'
    # A comment or reply quotes the title it discusses: "Comment on '...'".
    r'|(?:comments?\s+on|(?:authors?[\'’]?\s+)?reply\s+to)\b.*|(?:commentary|response\s+to)\s*:.*', re.I)


def notice_heading(first, title=''):
    """Is page 1 a correction, retraction or concern notice about an article?

    Such a notice repeats the article's title, DOI and authors, so it would
    otherwise pass as the article. A requested notice is recognised by its own
    title starting with the same word.
    """
    lines = [line.strip(' \t■▪●*') for line in first[:3000].splitlines()]
    # A notice puts its label in the masthead, above the repeated title.
    for line in [line for line in lines if line][:6]:
        if _BODY_HEADING.fullmatch(line):
            return False
        if _NOTICE_HEADING.fullmatch(line):
            # "Towards ... / Comments on Source Code" is the title wrapping.
            if title and contains_words(title, normalize_text(line)):
                continue
            label = normalize_text(re.split(r'[:\s]', line, maxsplit=1)[0])
            return not (title and title.split()[:1] == label.split()[:1])
    return False


def supplement_heading(first, title=''):
    """Is page 1 headed as supplementary material of an article?

    Only a heading before the article body counts, since a match rejects the
    download. Availability statements, wrapped sentences, a publisher's sidebar
    link and words of the article's own title are not headings.
    """
    # A mark before the words opens a footnote; after them it only refers to one.
    lines = [line.strip(' \t■▪●').rstrip(' \t*†‡§') for line in first[:5000].splitlines()]
    lines = [line for line in lines if line]
    for index, line in enumerate(lines[:60]):
        if _BODY_HEADING.fullmatch(line):
            return False
        match = _SUPPLEMENT_HEADING.fullmatch(line)
        if not match:
            continue
        if index >= _TOP_LINES and not _BROAD_HEADING.fullmatch(line[:match.start('rest')].strip()):
            continue
        # "... are given in the / Supporting Information." is a wrapped sentence.
        if index and re.search(r'(?:[,;(]|\b(?:the|in|see|of|for|and|or|to|as|our|its|their|this|these|'
                               r'electronic|online|from|with|by|an|a))$', lines[index - 1]):
            continue
        rest = match['rest']
        following = lines[index + 1:index + 3]
        caption = re.match(r'\s*(?:S?\d+)?\s*[.:]\s+(?=\S)', rest)
        if caption:  # "Supplementary Table S1. Raw data", "Appendix S1. Supporting Information"
            statement = ' '.join([rest[caption.end():], *following[:1]])
        elif re.fullmatch(r'(?:\s*(?:S?\d+|[IVXivx]+)(?:\s*[-–,]\s*S?\d+)*)?[\s.:\-–—*†‡]*', rest):
            if _ABOUT_THIS_ARTICLE.match(' '.join(following)):
                continue
            repeats = following and re.match(
                r'(?:the\s+)?(?:online\s+version|(?:electronic\s+)?'
                r'(?:supporting|supplementary|supplemental|additional)\s+(?:information|materials?|data|files?))\b',
                following[0], re.I)
            statement = ' '.join(following) if repeats else ''
        elif re.match(r'\s*[:\-–—|]', rest):
            statement = ' '.join([rest, *following[:1]])
        elif re.match(r'\s*(?:for|to|of)\b', rest, re.I):
            if _ABOUT_THIS_ARTICLE.match(' '.join([rest, *following[:1]])):
                continue
            statement = rest
        else:
            continue
        sidebar = re.search(r'read online|metrics\s*&\s*more|article recommendations',
                            ' '.join(lines[max(0, index - 3):index]), re.I)
        words = normalize_text(line)
        own_title = bool(title) and (title.startswith(words) or
                                     len(words.split()) >= 3 and f' {words} ' in f' {title} ')
        if not (_AVAILABILITY.search(statement) or sidebar or own_title):
            return True
    return False


_DUPLICATE_GROUP = re.compile(r'Multiple definitions in dictionary at byte (0x[0-9a-f]+) for key /Group')
# The /Group key itself, not the name in "/Type /Group".
_GROUP_KEY = re.compile(rb'(?<!/Type)(?<!/Type )/Group(?=[\x00\t\n\x0c\r <\[/])')


def _rename_repeated_groups(data):
    """Parse each object once and rename every extra /Group key found."""
    reader = PdfReader(BytesIO(data), strict=True)
    pending = [(number, generation) for generation, table in reader.xref.items() for number in table]
    renamed = 0
    while pending:
        number, generation = pending[-1]
        try:
            reader.get_object(IndirectObject(number, generation, reader))
        except PdfReadError as error:
            duplicate = _DUPLICATE_GROUP.fullmatch(str(error))
            keys = list(_GROUP_KEY.finditer(data, 0, int(duplicate[1], 16))) if duplicate else []
            if keys and renamed < 500:
                data = data[:keys[-1].start()] + b'/Grou_' + data[keys[-1].end():]
                renamed += 1
                # pypdf leaves a failed object marked as loading; start afresh.
                reader = PdfReader(BytesIO(data), strict=True)
                continue
        except Exception:
            pass  # The strict inspection decides about any other damage.
        pending.pop()
    return data


def read_pdf(data, inspect):
    """Run inspect(reader) strictly, tolerating only a repeated /Group key.

    pdfTeX output, including many ACL Anthology articles, repeats a figure's
    page group that viewers ignore. The extra keys are renamed in a private
    copy, byte for byte, so that every other strict check still applies. A
    duplicate that cannot be located in the file body rejects the file.
    """
    try:
        return inspect(PdfReader(BytesIO(data), strict=True))
    except PdfReadError as error:
        if not _DUPLICATE_GROUP.fullmatch(str(error)):
            raise
    return inspect(PdfReader(BytesIO(_rename_repeated_groups(data)), strict=True))


def predictor_image_length(stream):
    """Decoded length of a well-formed predictor image, without rebuilding pixels.

    pypdf reverses the predictor byte by byte in Python, which alone can use the
    whole validation budget on a figure-heavy article. The stream is still
    inflated under pypdf's limits, and every PNG row's filter type is checked
    (the TIFF predictor has nothing to check).
    Return None for anything else, so that the full decoder decides.
    """
    names = stream.get('/Filter')
    names = names if isinstance(names, list) else [names]
    parameters = stream.get('/DecodeParms')
    if isinstance(parameters, list) and len(parameters) == 1:
        parameters = parameters[0].get_object()
    if (stream.get('/Subtype') != '/Image' or names != ['/FlateDecode']
            or not isinstance(parameters, DictionaryObject)):
        return None
    predictor = parameters.get('/Predictor', 1)
    if predictor != 2 and predictor not in range(10, 16):
        return None
    columns, colors, bits = filters.FlateDecode._get_parameters(parameters)
    row = ceil(columns * colors * bits / 8) + 1
    if row > filters.get_configuration().flate_maximum_row_length:
        return None
    data = filters.decompress(stream._data)
    if not data:
        return None
    if predictor == 2:
        return len(data)
    if len(data) % row or max(data[::row]) > 4:
        return None
    return len(data) - len(data) // row


def _leading_text(reader):
    texts = []
    pages, total = list(reader.pages[:2]), len(reader.pages)
    # pdf_info has validated the structure; do not let a figure's repeated key
    # make text extraction skip it.
    reader.strict = False
    for page in pages:
        try:
            contents = page.get_contents()
            if contents is not None and len(contents.get_data()) > 2 * 1024 * 1024:
                texts.append('')
                continue
            texts.append((page.extract_text() or '')[:50000])
        except Exception:
            texts.append('')
    return texts, total


# "A", "A.", "J.-P." or "Yu.A.": never "LI" or "DOE", which are family names.
_INITIALS = re.compile(r'(?:(?:[^\W\d_]|[A-Z][a-z])\.-?)+|[A-ZÀ-ÖØ-Þ]')


def _author_tokens(name):
    """Words of one author name as supplied, given names or initials first."""
    name = unicodedata.normalize('NFC', str(name)).strip()
    # ACL Anthology appends a native spelling, "Shilin Zhou (周仕林)", that an
    # English article need not print.
    name = (re.sub(r'[(（][^()（）]*[)）]$', '', name) or name).strip().strip(',').strip()
    if name.count(',') == 1:
        family, given = name.split(',')
        return given.split() + family.split()
    tokens = name.split()
    split = len(tokens)
    while split > 1 and _INITIALS.fullmatch(tokens[split - 1]):
        split -= 1
    return tokens[split:] + tokens[:split]


# Where page 1's own heading ends: the abstract, introduction or keywords.
_HEADER_END = re.compile(r'^\s*(?:(?:\d+(?:\.\d+)*|[IVX]+)[.)]?\s+)?(?:abstract|introduction|summary|keywords?'
                         r'|background|a b s t r a c t|a r t i c l e\s+i n f o)(?![\w-]).*$', re.I | re.M)


def header_text(first, title=''):
    """Page 1 before the abstract or first section: title, authors, masthead.

    A citing paper names the expected title in its body or references, and its
    text contains many words that are also surnames ("An", "Long").
    """
    for end in _HEADER_END.finditer(first):
        words = normalize_text(end[0])
        # "Cross-lingual Transfer for / Abstract Meaning Representation" wraps the title.
        if title and len(words.split()) > 1 and contains_words(title, words):
            continue
        return first[:end.start()] if end.start() > 0 else first[:2500]
    return first[:2500]


_LINE_HYPHEN = re.compile(r'(\w)[-\u2010\u00ad][ \t]*\r?\n\s*(\w)')


def has_title(text, title):
    """Title words in a page, also when the layout broke a word at a line end.

    "dis-" + "tillation" is tried both joined and as two words, since a real
    hyphen ("Self-" + "Supervised") can stand at a line end too. A soft
    hyphen (U+00AD) is never part of a word.
    """
    if not title:
        return False
    for variant in (text, _LINE_HYPHEN.sub(r'\1\2', text).replace('\u00ad', '')):
        if contains_words(normalize_text(unicodedata.normalize('NFKC', variant)), title, True):
            return True
    return False


def contains_words(text, phrase, mark=False):
    """Whole-word phrase match on normalized text: "Part I" is not "Part II".

    mark=True also accepts a footnote number glued to the last word.
    """
    if not phrase:
        return False
    if not mark:
        return f' {phrase} ' in f' {text} '
    return bool(re.search(r'(?:^| )' + re.escape(phrase) + r'\d{0,2}(?: |$)', text))


def article_evidence(data, expected):
    texts, pages = read_pdf(data, _leading_text)
    text = '\n'.join(texts)
    first = texts[0] if texts else ''
    # Keep raw observations for review, but never use a recognized bibliography
    # as positive DOI, title, author or ArXiv evidence for its containing paper.
    identity_text = article_text(text)
    identity_first = article_text(first)
    wanted_doi = normalize_doi(expected.get('doi'))
    dois = doi_tokens(first, wanted_doi)
    # NFKC folds ligatures (ﬁ) and composes accents on both sides.
    title = normalize_text(unicodedata.normalize('NFKC', str(expected.get('title') or '')))
    title_match = len(title) >= 15 and has_title(identity_text, title)
    header = header_text(identity_first, title)
    # A short page 1 without an abstract or section heading is a cover page
    # (repository, publisher); the article's own heading then opens page 2.
    if len(texts) > 1 and len(normalize_text(identity_first)) < 600 and not _HEADER_END.search(identity_first):
        header += '\n' + header_text(article_text(texts[1]), title)
    header_title = title_match and has_title(header, title)
    authors = expected.get('authors') or []
    if isinstance(authors, str):
        authors = [authors.split(',')[0]]
    tokens = _author_tokens(authors[0]) if authors else []
    names = normalize_text(' '.join(tokens)).split()
    # In "Smith A." the last word is an initial, which any article would contain.
    surname = ([word for word in names if len(word) > 1 or not word.isascii()] or [''])[-1]
    author_text = normalize_text(unicodedata.normalize('NFC', identity_first))
    author_title = normalize_text(unicodedata.normalize('NFC', expected.get('title') or ''))
    if len(author_title) >= 15:
        # Title words cannot also serve as independent author evidence. Work
        # after normalization so line wrapping and punctuation behave alike.
        author_text = author_text.replace(author_title, ' ')
    author_match = bool(surname and surname in author_text.split())
    header_words = normalize_text(unicodedata.normalize('NFC', header))
    if len(author_title) >= 15:
        header_words = header_words.replace(author_title, ' ')
    header_author = bool(surname and surname in header_words.split())
    # An affiliation number is often glued to the surname ("Yuxiang Cai1").
    # Accept that only after the whole name with its given name spelled out:
    # "a Li2 anode" must not stand for an author "A. Li".
    # The length bound keeps the optional initials below from backtracking.
    if len(tokens) > 1 and 1 < len(names) <= 8 and len(names[0]) > 1:
        glued = r'\b' + r' (?:\w )?'.join(map(re.escape, names)) + r'[0-9¹²³⁰⁴-⁹]{1,3}\b'
        author_match = author_match or bool(re.search(glued, author_text))
        header_author = header_author or bool(re.search(glued, header_words))
    supplement = supplement_heading(first, title)
    notice = not supplement and notice_heading(first, title)
    arxiv = str(expected.get('arxiv_id') or '')
    arxiv_id = r'((?:\d{4}\.\d{4,5}|[a-zA-Z][a-zA-Z.\-]+/\d{7})(?:v[1-9]\d*)?)(?![\w.])'
    primary_arxiv = re.findall(r'^\s*arxiv\s*:\s*' + arxiv_id, identity_first[:3000], re.I | re.M)
    # arXiv stamps its own ID with the category ("arXiv:2301.00001v1 [cs.LG]");
    # when that stamp is present, a cited ID at the start of a line is not evidence.
    stamps = re.findall(r'^\s*arxiv\s*:\s*' + arxiv_id + r'\s*\[[^\]\n]{2,24}\]', identity_first[:3000], re.I | re.M)
    primary_arxiv = stamps or primary_arxiv
    same_arxiv = lambda value: value.casefold() == arxiv.casefold() if re.search(r'v[1-9]\d*$',arxiv) else re.sub(r'v[1-9]\d*$','',value,flags=re.I).casefold() == arxiv.casefold()
    arxiv_match = bool(arxiv and any(same_arxiv(value) for value in primary_arxiv))
    identity_dois = doi_tokens(identity_first, wanted_doi)
    doi_match = bool(wanted_doi and wanted_doi in identity_dois)
    primary_dois = primary_doi_evidence(first, wanted_doi,
        (expected.get(key) for key in ('journal', 'venue', 'publicationName')))
    # A title/author match cannot override a conflicting primary identifier. A
    # DOI cut short by a line break the text does not show is not a conflict.
    mismatch = bool(wanted_doi and any(value != wanted_doi and not _cut_doi(value, wanted_doi)
                                       for value in primary_dois))
    mismatch = mismatch or bool(arxiv and primary_arxiv and not arxiv_match)
    strong_doi = doi_match and (title_match or author_match or (not title and wanted_doi in primary_dois))
    # Without an identifier, title and author must both stand in page 1's own
    # heading; a citing paper repeats them only in its body or references.
    named = header_title and header_author
    status = 'identity_mismatch' if mismatch else 'identity_verified' if (strong_doi or arxiv_match or named) and not (supplement or notice) else 'needs_review'
    kind = 'supplement' if supplement else 'notice' if notice else 'article_candidate'
    return {'structure': 'valid', 'identity_status': status, 'document_kind': kind,
            'doi_match': doi_match, 'arxiv_match': arxiv_match, 'title_match': title_match,
            'first_author_match': author_match, 'observed_dois': dois[:20], 'observed_arxiv_ids':primary_arxiv[:20], 'text_available': bool(text.strip()),
            'checked_pages': min(2, pages)}


def main():
    from research_common import pdf_info, SETTINGS
    request = json.loads(sys.stdin.read())
    SETTINGS['max_bytes'] = request['max_bytes']
    data = Path(request['path']).read_bytes()
    info = pdf_info(data)
    info['validation'] = article_evidence(data, request.get('expected') or {})
    print(json.dumps(info))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'error': type(error).__name__ + ': ' + str(error)}))
        sys.exit(1)
