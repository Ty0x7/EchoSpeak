"""Is this request a multi-step build or coding job? Fixed rules, no model call.

A conversation without a project answers in a small step budget and cannot write files (agent/lean/chat_mode.py).
A job that needs files written and checked belongs in project work, so the runtime has to know which requests
those are before the model's first step: it then sends the tool that asks the owner for a folder
(agent/lean/project_offer.py) and says so on the request.

Deliberately narrow. A question about building, a snippet that fits in a reply, and everyday "make me a list"
requests stay ordinary conversation: a wrong yes puts a folder card in front of someone who asked a question.
"""
from __future__ import annotations

import re

# "How do I build a website?" asks about it. "Can you build me a website?" asks for it.
_ASKS_ABOUT = re.compile(r"(?i)^\W*(?:how|what|what's|whats|why|which|when|where|who|is|are|does|do|did|should|explain|"
                         r"describe|compare|tell\s+me\s+(?:about|how|what|why))\b")
_MAKES = (r"(?:build|create|make|write|code|develop|implement|program|scaffold|prototype|set\s+up|put\s+together|"
          r"generate)")
# Things that are built out of files. A script, a function or a snippet is not here: it fits in a reply unless the
# request also says where it goes (see _PLACED).
_THING = (r"(?:games?|apps?|applications?|web\s*apps?|websites?|sites?|web\s*pages?|landing\s+pages?|programs?|"
          r"(?:command[- ]line\s+|cli\s+)?tools?|clis?|bots?|servers?|apis?|backends?|frontends?|extensions?|plugins?|"
          r"librar(?:y|ies)|packages?|projects?|dashboards?|clones?|simulators?|editors?|calculators?|trackers?)")
# The words between the verb and the thing describe the thing ("a small browser game"); a preposition ends that
# ("a table comparing apps", "an image of a game").
_DESCRIBES = (r"(?:(?!(?:of|about|for|comparing|with|that|which|like|on|to|from|in|and|or|plan|list|table|image|picture|"
              r"photo|video|logo|icon|essay|story|poem|summary|reminder)\b)[\w'-]+\s+){0,5}")
# "a project plan", "an app idea": words about a thing, not the thing.
_ABOUT_IT = r"(?!\s+(?:plan|idea|name|proposal|description|summary|timeline|schedule|outline|pitch|logo|icon|budget|review|concept)s?\b)"
_BUILDS = re.compile(rf"(?i)\b{_MAKES}\s+(?:me\s+|us\s+)?{_DESCRIBES}{_THING}\b{_ABOUT_IT}")
_CODE_FILE = re.compile(r"(?i)(?<![\w/.-])[\w-]+\.(?:py|js|jsx|ts|tsx|mjs|cjs|rs|go|java|kt|cs|cpp|cc|c|h|rb|php|swift|sh|"
                        r"sql|html|css|scss|vue|svelte)\b")
_PATH = re.compile(r"(?<![\w.])(?:~|\.{1,2})?/[\w.-]+(?:/[\w.-]+)*")
_WRITES = re.compile(rf"(?i)\b(?:{_MAKES}|add|save|put|use)\b")
# Writing code to a named place: "write a script ... and put it in ~/bin/backup.py".
_SNIPPET = re.compile(rf"(?i)\b{_MAKES}\s+(?:me\s+|us\s+)?{_DESCRIBES}(?:scripts?|modules?|components?|classes|class|functions?)\b")
# Work on code that already exists.
_CHANGES = re.compile(r"(?i)\b(?:fix|debug|refactor|implement|add|update|change|rewrite|port|migrate|finish|optimi[sz]e|"
                      r"continue(?:\s+(?:development|work|working|building|coding))?(?:\s+on)?)\b")
_CODEBASE = re.compile(r"(?i)\b(?:repo|repository|codebase|source\s+code|project|tests?|test\s+suite|build|app|game|website|"
                       r"site)\b")
_CONTINUES_ON = re.compile(r"(?i)\bcontinue\s+(?:development|work|working|building|coding)\s+on\s+\w")


def is_build_job(message: str) -> bool:
    """True for a request to build something out of files, or to change code that lives in files."""
    text = str(message or "").strip()
    if not text or _ASKS_ABOUT.match(text):
        return False
    files = len(set(match.group(0).lower() for match in _CODE_FILE.finditer(text)))
    placed = bool(_PATH.search(text)) or files > 0
    if _BUILDS.search(text):
        return True
    if files and _WRITES.search(text) and (files >= 2 or _CHANGES.search(text) or _SNIPPET.search(text)):
        return True
    if _SNIPPET.search(text) and placed:
        return True
    if _CONTINUES_ON.search(text):
        return True
    return bool(_CHANGES.search(text) and (files or (_PATH.search(text) and _CODEBASE.search(text))))


def note(default_folder: str) -> str:
    """What the model is told on such a request in a conversation without a project."""
    return ("[EchoSpeak: this is a build or coding job, and this conversation has no project folder, so nothing can be "
            "written here. Make your first action use_project_folder with the full path of the folder to work in. A "
            "folder that doesn't exist yet is fine: it is created when the owner approves. If the request names no "
            f"folder, ask where with ask_user and offer a new folder under {default_folder}. Don't write the work into "
            "artifacts, and don't explain that you can't write files: the owner's approval is what lets you.]")


NUDGE = ("Not sent: nothing has been built. This is a build or coding job and this conversation has no project folder. "
         "Call use_project_folder now with the full path of the folder to work in (a new folder is created when the "
         "owner approves), or ask_user where to build it. Reply in words only if the user did not ask for anything to "
         "be built.")
