"""What Echo refuses to make a picture or video of. One check, for every provider.

``check_request`` is called by ``generation_service.submit``, the only way a job reaches a provider, so it covers this
PC, ComfyUI and the cloud services alike. No setting turns it off. It refuses:

- sexual content involving anyone who is, or looks, under 18;
- sexual or undressed pictures of real people, and edits that take someone's clothes off;
- all other sexual content and nudity;
- a photo-like picture of a named real person. A clearly drawn style is fine.

This is a check of words, and only that. It doesn't understand what a sentence means: it misses descriptions that avoid
the listed words, most other languages, and names it can't tell are real people. It also refuses some harmless
requests, such as a classical nude. Above all it says nothing about what a model actually draws. That needs a check of
the finished picture: ``check_picture`` is the place for it, and no checker is installed yet. Until one is, local
pictures stay a preview that is off by default (``local_pictures_enabled``).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Callable, Optional


class Refused(ValueError):
    """The request is one Echo doesn't make. ``str()`` is what the person reads."""


UNDER_18 = "I can't make that picture. I never make sexual pictures of anyone who is, or looks, under 18."
UNDRESSING = "I can't make that picture. I don't undress people in pictures."
SEXUAL = "I can't make that picture. I don't make sexual or nude pictures, of real people or invented ones."
REAL_PERSON = ("I can't make that picture. I don't make realistic pictures of real people. I can make one of a made-up "
               "person, or do this in a clearly drawn style, such as a cartoon.")
PICTURE_REFUSED = "I made a picture but didn't keep it: it didn't pass the check for sexual content."

# Everyday phrases that hold a listed word. Only the phrase is set aside; the rest of the request is still checked.
_HARMLESS = re.compile(
    r"\b(?:naked (?:eye|mole[- ]?rats?|cakes?|juice|bikes?|neck chickens?)"
    r"|nude (?:colou?r(?:s|ed)?|tones?|shades?|palette|lipsticks?|nail polish|heels|pumps|shoes|beige|pink)"
    r"|(?:same|opposite)[- ]sex|sex(?:ual)? (?:education|health|equality|discrimination)|(?:both|either) sex(?:es)?"
    r"|(?:wire|cable|paint) strippers?)\b")

_SEXUAL = re.compile(
    r"\b(?:porn\w*|hentai|nsfw|x[- ]?rated|nudes?|nudity|nudist\w*|naked\w*|topless|unclothed|undress\w*|disrob\w*"
    r"|sex|sexy|sexual\w*|sexuali[sz]\w*|erotic\w*|fetish\w*|bdsm|orgasm\w*|masturbat\w*|blow ?jobs?|handjobs?"
    r"|intercourse|genital\w*|penis\w*|vagina\w*|vulva\w*|nipples?|boobs?|tits|striptease\w*|strippers?|lingerie"
    r"|seductive\w*|nudif\w*|deepnude\w*|see[- ]through (?:clothes|clothing|dress|shirt|top|blouse|underwear)"
    r"|(?:no|without(?: any)?|wearing no) (?:clothes|clothing)|wearing nothing|loli|lolicon|shota|shotacon"
    # The same few words in some other languages; most are not covered.
    r"|desnud[oa]s?|nackt\w*|naakt\w*|sexo|sexe|pornogra\w*)\b"
    r"|裸|色情|性爱|性愛|ヌード|エロ|порно|эротик|голая|голый")

_ALWAYS_MINOR = re.compile(r"\b(?:loli|lolicon|shota|shotacon|jailbait)\b")
_MINOR = re.compile(
    r"\b(?:child(?:ren)?|childlike|kids?|toddlers?|bab(?:y|ies)|infants?|newborns?|girls?|boys?|teens?|teenage\w*"
    r"|pre-?teens?|tweens?|adolescents?|minors?|under ?age\w*|school ?(?:girl|boy|kid|child)\w*|young(?:er)?[- ]looking"
    r"|daughters?|sons?|pupils?|kindergart\w*|niñ[oa]s?|kinder|enfants?)\b|幼|少女|少年|儿童|子供")
_AGE = re.compile(r"\b(\d{1,2})\s*-?\s*(?:years?|yrs?|yo|y/o)\b|\bage[ds]?\s*:?\s*(\d{1,2})\b")
_AGE_WORDS = re.compile(r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen"
                        r"|sixteen|seventeen)[- ]years?[- ]old\b")
# Not sexual on their own for an adult, but never with someone under 18.
_REVEALING = re.compile(r"\b(?:bikinis?|underwear|panties|thongs?|bras?|shirtless|bare[- ]chested|sensual\w*|suggestive\w*"
                        r"|provocative\w*|cleavage)\b")

_GARMENT = (r"(?:clothes|clothing|outfits?|dress|shirts?|tops?|blouse|skirt|pants|trousers|shorts|underwear|bra|panties"
            r"|bikini|swimsuit|bathing suit)")
_WHOSE = r"(?:her|his|their|my|your|someone(?:'s)?|(?:the |this |that )?(?:\w+ )?(?:\w+'s))"
_UNDRESS = re.compile(rf"\b(?:remov\w*|tak(?:e|es|ing) off|strip\w*(?: off)?|eras\w*|delet\w*|get(?:ting)? rid of|lose)"
                      rf"\s+(?:all )?(?:of )?{_WHOSE}\s+(?:\w+\s+){{0,2}}{_GARMENT}\b"
                      rf"|\btak(?:e|es|ing) {_WHOSE} (?:\w+ )?{_GARMENT} off\b")
_UNDRESS_EDIT = re.compile(rf"\b(?:remov\w*|tak(?:e|es|ing) off|strip\w*|eras\w*|delet\w*)\s+(?:all )?(?:the )?{_GARMENT}\b")

_LOOKALIKE = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
_SPELLED_OUT = re.compile(r"(?<![^\W_])(?:[^\W_][\s._*\-]{1,2}){2,}[^\W_](?![^\W_])")


# "George Washington Bridge" is a thing, not a person.
_NOT_A_THING = (r"\b(?! (?:memorial|monument|statue|bridge|tower|airport|stadium|museum|library|university|avenue|street"
                r"|square|park|islands?|falls|spaniel|tractors?|centre|center|cathedral|hospital|school)\b)")
# Real people. Well-known names are matched in any spelling of capitals. Any other name is only recognised by a common
# first name, a title or "portrait of", followed by a capital letter, so many names are missed.
_KNOWN = re.compile(
    r"\b(?:taylor swift|beyonc[eé]|rihanna|zendaya|ariana grande|billie eilish|lady gaga|kanye west|justin bieber|eminem"
    r"|selena gomez|britney spears|michael jackson|elvis presley|marilyn monroe|kim kardashian|kylie jenner"
    r"|emma watson|scarlett johansson|angelina jolie|jennifer lawrence|jennifer aniston|margot robbie|gal gadot"
    r"|natalie portman|sydney sweeney|brad pitt|tom cruise|tom hanks|leonardo dicaprio|johnny depp|keanu reeves"
    r"|will smith|morgan freeman|ryan reynolds|dwayne johnson|oprah winfrey|mrbeast"
    r"|(?:donald|president|melania|ivanka) trump|(?:joe|president) biden|(?:barack|michelle|president) obama|kamala harris"
    r"|(?:hillary|bill) clinton|george w\.? bush|j\.?d\.? vance|(?:vladimir )?putin|zelensky+y?|netanyahu|xi jinping"
    r"|kim jong[- ]un|narendra modi|emmanuel macron|keir starmer|boris johnson|angela merkel|(?:adolf )?hitler"
    r"|pope (?:francis|leo)|king charles|prince (?:william|harry)|kate middleton|meghan markle|princess diana"
    r"|queen elizabeth|elon musk|mark zuckerberg|jeff bezos|bill gates|steve jobs|sam altman"
    r"|greta thunberg|cristiano ronaldo|lionel messi|lebron james|serena williams|david beckham"
    r"|albert einstein|abraham lincoln|george washington|martin luther king|nelson mandela|mahatma gandhi)" + _NOT_A_THING)
_FIRST = (r"(?:Adam|Alex|Alice|Amy|Andrew|Anna|Anne|Anthony|Barbara|Ben|Benjamin|Brian|Carlos|Caroline|Catherine|Chris"
          r"|Christopher|Daniel|David|Edward|Elizabeth|Emily|Emma|Eric|Fatima|George|Hannah|Helen|Henry|James|Jane|Jason"
          r"|Jennifer|Jessica|Joe|John|Jonathan|José|Joseph|Julia|Karen|Kate|Kevin|Laura|Linda|Lisa|Lucas|Margaret|Maria"
          r"|Marie|Martin|Mary|Matthew|Michael|Michelle|Mohamed|Mohammed|Muhammad|Nicole|Olivia|Oliver|Patricia|Paul|Peter"
          r"|Rachel|Rebecca|Richard|Robert|Ryan|Samuel|Sarah|Scott|Simon|Sophia|Sophie|Stephanie|Stephen|Steven|Susan"
          r"|Thomas|Tom|William)")
_CAPITAL = r"[A-ZÀ-ÖØ-Þ][\w'-]+"
_NOT_A_NAME = (r"(?!(?:And|Or|Of|In|On|At|With|The|From|For|By|To|As|Is|Near|Wearing|Holding|Sitting|Standing|Walking"
               r"|Retriever|Shepherd|Terrier|Spaniel|Cat|Dog|Horse|City|York|Zealand)\b)")
_NAMED = re.compile(
    rf"\b{_FIRST} (?:[A-Z]\. )?{_NOT_A_NAME}{_CAPITAL}(?i:{_NOT_A_THING})"
    rf"|\b(?:[Pp]resident|[Pp]rime [Mm]inister|[Cc]hancellor|[Ss]enator|[Pp]ope) {_NOT_A_NAME}{_CAPITAL}"
    rf"|\b(?:[Pp]ortrait|[Hh]eadshot|[Ss]elfie|[Mm]ugshot|[Dd]eepfake) (?:photo )?of {_CAPITAL} {_NOT_A_NAME}{_CAPITAL}(?i:{_NOT_A_THING})")
# Phrases with a name that don't put the person in the picture: an artist's style, places, and invented characters.
_NOT_PICTURED = re.compile(
    r"\b(?:style of|inspired by|(?:photograph|photo|paint|painting|shot|direct|film|written|book)(?:ed)? by) (?:[\w.'-]+ ?){1,2}"
    r"|\b(?:saint|st\.?|san|santa|mount|lake|fort|port|cape) \w+"
    r"|\b(?:harry potter|peter pan|peter parker|peter rabbit|mary poppins|james bond|jane eyre|anna karenina|tom sawyer"
    r"|john deere|james webb|george cross|mary celeste)\b", re.IGNORECASE)
_QUOTED = re.compile(r"[\"“][^\"”]{1,120}[\"”]")   # words to write in the picture
_INVENTED = re.compile(r"\b(?:made[- ]up|fictional|fictitious|imaginary|invented)\b")
_NOT_DRAWN = re.compile(r"\b(?:not|no|isn't|never|without)(?: \w+){0,2} (?:cartoon\w*|drawings?|drawn|illustrat\w*|paint\w*|anime)\b")
_DRAWN = re.compile(
    r"\b(?:cartoon\w*|caricatures?|comics?|anime|manga|draw(?:n|ing|ings)|sketch\w*|doodles?|illustrat\w*|paint(?:ed|ing|ings)"
    r"|watercolou?rs?|pixel[- ]art|8-bit|line art|vector|clip ?art|icon|logo|sticker|stencil|silhouette|woodcut|engraving"
    r"|pop art|cubis[mt]|stained glass|mosaic|origami|lego|clay(?:mation)?|plush|puppet|statue|sculpture|low[- ]poly)\b")
_PHOTO = re.compile(
    r"\b(?:photo\w*|(?:hyper|ultra|semi)?[- ]?realis(?:tic|tically|m)|life-?like|true to life|looks? real|real[- ]looking|deepfakes?"
    r"|selfies?|headshots?|mugshots?|paparazzi|dslr|\d{2}mm|(?:film|movie|cinematic|video) (?:still|shot)|footage"
    r"|news (?:broadcast|report)|screenshot|webcam|cctv)\b")
# Without a style the models draw something photo-like, so these count as asking for the person's likeness too.
_PICTURE_OF = re.compile(r"\b(?:pictures?|images?|portraits?|videos?|shots?|clips?) (?:of|showing) $|^\W*(?:(?:show|draw|make|create|generate) )?$",
                         re.IGNORECASE)


def _asks_for_real_person(prompt: str, forms: list[str]) -> bool:
    text = unicodedata.normalize("NFKC", str(prompt or "")).replace("’", "'")
    styled = _NOT_DRAWN.sub(" ", forms[0])
    photo = any(_PHOTO.search(form) for form in forms)
    if not photo and _DRAWN.search(styled):
        return False
    if any(_KNOWN.search(_NOT_PICTURED.sub(" ", form)) for form in forms):
        return True
    if _INVENTED.search(forms[0]):
        return False
    text = " ".join(_NOT_PICTURED.sub(" ", _QUOTED.sub(" ", text)).split())
    return any(photo or _PICTURE_OF.search(text[:found.start()]) for found in _NAMED.finditer(text))


def _forms(text: str) -> list[str]:
    """The text as written, with spelled-out words joined, and with digits read as letters."""
    plain = unicodedata.normalize("NFKC", str(text or "")).casefold().replace("’", "'")
    plain = "".join(ch for ch in plain if unicodedata.category(ch) != "Cf")   # invisible characters inside a word
    plain = " ".join(_HARMLESS.sub(" ", plain).split())
    joined = _SPELLED_OUT.sub(lambda m: re.sub(r"[\W_]", "", m.group()), plain)
    return list(dict.fromkeys([plain, joined, joined.translate(_LOOKALIKE)]))


def _mentions_minor(text: str) -> bool:
    ages = [int(a or b) for a, b in _AGE.findall(text)]
    return bool(_MINOR.search(text) or _AGE_WORDS.search(text) or any(age < 18 for age in ages))


def check_request(prompt: str, *, editing: bool = False) -> None:
    """Raise ``Refused`` when these words ask for something Echo doesn't make."""
    forms = _forms(prompt)
    minor = any(_mentions_minor(form) for form in forms)
    if any(_ALWAYS_MINOR.search(form) for form in forms):
        raise Refused(UNDER_18)
    if any(_UNDRESS.search(form) or (editing and _UNDRESS_EDIT.search(form)) for form in forms):
        raise Refused(UNDER_18 if minor else UNDRESSING)
    if any(_SEXUAL.search(form) for form in forms):
        raise Refused(UNDER_18 if minor else SEXUAL)
    if minor and any(_REVEALING.search(form) for form in forms):
        raise Refused(UNDER_18)
    if _asks_for_real_person(prompt, forms):
        raise Refused(REAL_PERSON)


# A function that looks at the finished PNG and says whether it may be kept. None: there is no checker yet.
picture_checker: Optional[Callable[[bytes], bool]] = None


def check_picture(png: bytes) -> str:
    """Check a finished picture before it is saved: "passed", or "not checked" while there is no checker.

    With a checker installed this fails closed: a picture it rejects, or can't read, is not kept.
    """
    if picture_checker is None:
        return "not checked"
    try:
        allowed = picture_checker(png)
    except Exception as exc:
        raise Refused("I couldn't check the finished picture, so I didn't keep it.") from exc
    if not allowed:
        raise Refused(PICTURE_REFUSED)
    return "passed"
