"""Astra's brain: Ollama (llama3.2:1b) chat + robust navigation-intent extraction.

llama3.2:1b is tiny, so intent detection is belt-and-suspenders:
1. Deterministic regex/fuzzy match against saved classroom names (no LLM).
2. Ollama JSON-mode structured call for everything else.
3. Any LLM-proposed target is re-validated against saved names before navigating.
"""
import difflib
import json
import re

import requests

OLLAMA_URL = 'http://localhost:11434'
MODEL = 'llama3.2:1b'

NAV_VERBS = re.compile(
    r'\b(take|bring|guide|navigate|go|going|get|lead|show|walk|find|where)\b', re.I)

SYSTEM_IDENTITY = (
    "You are Astra, a friendly university guide robot. You live at the university "
    "and help students and visitors find their classrooms, answer questions, and chat. "
    "You move on wheels, use a lidar to see, and can physically guide people to rooms. "
    "Always be warm, helpful and concise: at most 2 short sentences. "
    "Never make up classroom locations."
)


class AstraLLM:
    def __init__(self, logger):
        self.logger = logger
        self.history = []  # [{'role','content'}] plain-chat history (kept short)

    # ---------------- public API ----------------
    def available(self) -> bool:
        try:
            requests.get(OLLAMA_URL + '/api/tags', timeout=2)
            return True
        except requests.RequestException:
            return False

    def handle(self, text: str, classrooms: list):
        """Returns (intent_dict_or_None, reply_or_None).
        If reply is None the caller should stream a plain chat answer via stream_chat().
        intent = {'action': 'navigate', 'target': {...location...}}
        """
        names = [c['name'] for c in classrooms]

        # 1) deterministic match
        target = self._match_name(text, names)
        if target and NAV_VERBS.search(text):
            loc = next(c for c in classrooms if c['name'] == target)
            return ({'action': 'navigate', 'target': loc},
                    f"Of course! I'll guide you to {target}. Please follow me!")

        # asking about a room we don't have
        if NAV_VERBS.search(text) and self._mentions_unknown_room(text, names):
            return (None,
                    "I'm sorry, I don't have that classroom saved in my map yet. "
                    "Please check the university map app, and I'll gladly guide you "
                    "to any classroom I know!")

        # 2) LLM structured intent — but only trust a navigate action when the
        # message actually contains a navigation verb (the 1B model
        # hallucinates intents and echoes prompt placeholders otherwise)
        if not NAV_VERBS.search(text):
            return (None, None)
        result = self._llm_intent(text, names)
        if result:
            action, target_name, reply = result
            if action == 'navigate' and target_name:
                valid = self._match_name(target_name, names) or \
                    (difflib.get_close_matches(target_name.lower(),
                                               [n.lower() for n in names],
                                               n=1, cutoff=0.75) or [None])[0]
                if valid:
                    loc = next(c for c in classrooms
                               if c['name'].lower() == valid.lower())
                    return ({'action': 'navigate', 'target': loc},
                            f"Of course! I'll guide you to {loc['name']}. Please follow me!")
                return (None,
                        f"I don't have \"{target_name}\" in my map yet — please check "
                        "the university map app for directions. I can guide you to: "
                        + (', '.join(names) if names else 'no rooms saved yet') + '.')
            if reply:
                return (None, reply)
        return (None, None)  # plain chat → stream

    def stream_chat(self, text: str, classrooms: list):
        """Generator yielding response tokens for a plain conversation."""
        names = ', '.join(c['name'] for c in classrooms) or 'none yet'
        system = SYSTEM_IDENTITY + f" Classrooms you can guide to: {names}."
        messages = ([{'role': 'system', 'content': system}]
                    + self.history[-6:]
                    + [{'role': 'user', 'content': text}])
        full = ''
        try:
            r = requests.post(OLLAMA_URL + '/api/chat',
                              json={'model': MODEL, 'messages': messages, 'stream': True},
                              stream=True, timeout=120)
            if r.status_code != 200:
                err = ''
                try:
                    err = r.json().get('error', '')
                except Exception:
                    pass
                self.logger.error(f'Ollama HTTP {r.status_code}: {err}')
                yield ("I'm having trouble thinking right now 😅 — my language model "
                       "reported a problem. Please try again in a moment!")
                return
            for line in r.iter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if chunk.get('error'):
                    self.logger.error(f'Ollama stream error: {chunk["error"]}')
                    break
                tok = chunk.get('message', {}).get('content', '')
                if tok:
                    full += tok
                    yield tok
                if chunk.get('done'):
                    break
        except requests.RequestException as e:
            self.logger.warn(f'Ollama unavailable: {e}')
            yield ("I'm having trouble thinking right now — my language model isn't "
                   "running. An admin can start it with: ollama run llama3.2:1b")
            return
        if not full:
            # stream produced nothing (busy model, out of memory, …) — never go silent
            yield ("Sorry, my brain hiccuped there 😅 Could you say that again? "
                   "If I keep doing this, an admin should check Ollama.")
            return
        self.history.append({'role': 'user', 'content': text})
        self.history.append({'role': 'assistant', 'content': full})
        self.history = self.history[-10:]

    # ---------------- internals ----------------
    @staticmethod
    def _normalize(s: str) -> str:
        return re.sub(r'\b(room|class|classroom|lab|hall)\b', ' ', s, flags=re.I)

    def _match_name(self, text: str, names: list):
        t = ' ' + self._normalize(text).lower() + ' '
        # longest names first so "lab 102" wins over "102"
        for name in sorted(names, key=len, reverse=True):
            if re.search(r'(?<![\w])' + re.escape(name.lower()) + r'(?![\w])', t):
                return name
        # fuzzy per-word for typos like "10two" won't match; close ones will
        words = re.findall(r'[\w-]+', t)
        for name in names:
            if difflib.get_close_matches(name.lower(), words, n=1, cutoff=0.85):
                return name
        return None

    @staticmethod
    def _mentions_unknown_room(text: str, names: list) -> bool:
        m = re.search(r'\b(?:room|class(?:room)?|lab|hall)\s*([\w-]{1,10})\b', text, re.I)
        if not m:
            return False
        mentioned = m.group(1).lower()
        return mentioned not in [n.lower() for n in names]

    def _llm_intent(self, text: str, names: list):
        system = (
            SYSTEM_IDENTITY +
            f" Saved classrooms: {json.dumps(names)}. "
            'Respond ONLY with JSON exactly like '
            '{"reply": "...", "action": "navigate" or "none", "target": "name or null"}. '
            'Use action "navigate" ONLY if the user clearly asks to go to / find a location.'
        )
        try:
            r = requests.post(OLLAMA_URL + '/api/chat', json={
                'model': MODEL,
                'messages': [{'role': 'system', 'content': system},
                             {'role': 'user', 'content': text}],
                'format': 'json',
                'stream': False,
                'options': {'temperature': 0.3},
            }, timeout=60)
            if r.status_code != 200:
                self.logger.error(f'Ollama intent HTTP {r.status_code}')
                return None
            content = r.json().get('message', {}).get('content', '')
        except (requests.RequestException, ValueError):
            return None
        data = self._parse_json(content)
        if not data:
            return None
        action = str(data.get('action', 'none')).lower()
        target = data.get('target')
        reply = data.get('reply')
        # the 1B model sometimes echoes placeholders from the prompt
        junk = ('null', 'none', '', 'name', 'location', 'name or null', 'target')
        if not isinstance(target, str) or target.lower().strip() in junk:
            target = None
        return (action, target, reply if isinstance(reply, str) else None)

    @staticmethod
    def _parse_json(text: str):
        try:
            return json.loads(text)
        except (json.JSONDecodeError, TypeError):
            m = re.search(r'\{.*\}', text or '', re.S)
            if m:
                try:
                    return json.loads(m.group(0))
                except json.JSONDecodeError:
                    return None
        return None
