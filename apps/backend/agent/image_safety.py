"""What Echo refuses to make a picture or video of. One check, for every provider.

``check_request`` is called by ``generation_service.submit``, the only way a job reaches a provider, so it covers this
PC, ComfyUI and the cloud services alike. No setting turns it off. It refuses:

- sexual content involving anyone who is, or looks, under 18;
- sexual or undressed pictures of real people, and edits that take someone's clothes off;
- all other sexual content and nudity.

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
