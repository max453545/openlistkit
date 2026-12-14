import hashlib
import json
import math
import re
from typing import Any

import httpx

from app.core.config import get_settings

EMBEDDING_DIM = 1536

_INDUSTRY_KEYWORDS: dict[str, str] = {
    "saas": "SaaS",
    "fintech": "FinTech",
    "ai": "AI / Machine Learning",
    "machine learning": "AI / Machine Learning",
    "healthcare": "Healthcare",
    "healthtech": "Healthcare",
    "ecommerce": "E-Commerce",
    "e-commerce": "E-Commerce",
    "devtools": "Developer Tools",
    "developer tools": "Developer Tools",
    "cybersecurity": "Cybersecurity",
    "security": "Cybersecurity",
    "logistics": "Logistics",
    "edtech": "EdTech",
    "marketing": "MarTech",
    "martech": "MarTech",
    "biotech": "Biotech",
    "cloud": "Cloud Infrastructure",
}

_COUNTRY_ALIASES: dict[str, str] = {
    "united states": "US",
    "usa": "US",
    "u.s.": "US",
    "us": "US",
    "united kingdom": "UK",
    "uk": "UK",
    "britain": "UK",
    "canada": "Canada",
    "germany": "Germany",
    "france": "France",
    "india": "India",
    "australia": "Australia",
    "singapore": "Singapore",
    "netherlands": "Netherlands",
}

_TITLE_KEYWORDS = [
    "ceo",
    "cto",
    "cfo",
    "coo",
    "cmo",
    "cro",
    "founder",
    "co-founder",
    "vp sales",
    "vp of sales",
    "vp engineering",
    "vp marketing",
    "head of growth",
    "head of sales",
    "head of engineering",
    "director",
    "engineer",
    "manager",
]

_TECH_KEYWORDS = [
    "python",
    "go",
    "golang",
    "rust",
    "react",
    "next.js",
    "nextjs",
    "typescript",
    "kubernetes",
    "aws",
    "gcp",
    "postgres",
    "postgresql",
    "stripe",
    "hubspot",
    "salesforce",
    "snowflake",
]


def deterministic_hash_embedding(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    vec = [0.0] * dim
    cleaned = re.sub(r"[^a-z0-9\s]", " ", text.lower())
    tokens = [t for t in cleaned.split() if len(t) >= 2]
    features: list[tuple[str, float]] = []

    for tok in tokens:
        features.append((f"w:{tok}", 1.5))
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                features.append((f"c3:{tok[i:i+3]}", 0.35))
    for i in range(len(tokens) - 1):
        features.append((f"b:{tokens[i]}_{tokens[i+1]}", 1.2))

    if not features:
        features.append(("empty", 1.0))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign * weight

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [round(v / norm, 6) for v in vec]
    return vec


def deterministic_parse_icp(query: str) -> dict[str, Any]:
    q_low = query.lower()
    industries: list[str] = []
    for kw, canonical in _INDUSTRY_KEYWORDS.items():
        if re.search(rf"\b{re.escape(kw)}\b", q_low) and canonical not in industries:
            industries.append(canonical)

    countries: list[str] = []
    for alias, canonical in _COUNTRY_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", q_low) and canonical not in countries:
            countries.append(canonical)

    min_emp: int | None = None
    max_emp: int | None = None
    range_match = re.search(r"(\d{1,6})\s*(?:-|to)\s*(\d{1,6})\s*(?:employees|staff|people|headcount)?", q_low)
    if range_match:
        min_emp = int(range_match.group(1))
        max_emp = int(range_match.group(2))
    else:
        gt_match = re.search(r"(?:more than|over|above|>=|>|at least)\s*(\d{1,6})\s*(?:employees|staff|people)?", q_low)
        lt_match = re.search(r"(?:under|below|less than|<=|<|up to)\s*(\d{1,6})\s*(?:employees|staff|people)?", q_low)
        if gt_match:
            min_emp = int(gt_match.group(1))
        if lt_match:
            max_emp = int(lt_match.group(1))
        if min_emp is None and max_emp is None:
            if "enterprise" in q_low:
                min_emp = 1000
            elif "mid-market" in q_low or "midmarket" in q_low:
                min_emp, max_emp = 50, 500
            elif "startup" in q_low or "seed" in q_low:
                min_emp, max_emp = 1, 50

    titles = [t for t in _TITLE_KEYWORDS if re.search(rf"\b{re.escape(t)}\b", q_low)]
    tech_stack = [t for t in _TECH_KEYWORDS if re.search(rf"\b{re.escape(t)}\b", q_low)]

    stop = {
        "find", "companies", "leads", "contacts", "with", "that", "using", "in", "and", "or",
        "the", "for", "from", "employees", "staff", "people", "at", "of", "to", "b2b",
    }
    raw_words = [w for w in re.findall(r"[a-z0-9]+", q_low) if len(w) > 2 and w not in stop and not w.isdigit()]

    return {
        "industries": industries,
        "countries": countries,
        "min_employee_count": min_emp,
        "max_employee_count": max_emp,
        "titles": titles,
        "tech_stack": tech_stack,
        "keywords": raw_words[:10],
        "parser": "deterministic_fallback",
    }


def deterministic_classify_sentiment(subject: str, body_text: str, event_type: str = "reply") -> str:
    if event_type == "bounce":
        return "bounce"
    if event_type == "oof":
        return "oof"
    if event_type == "unsubscribe":
        return "unsubscribe"

    combined = f"{subject}\n{body_text}".lower()
    if any(k in combined for k in ("unsubscribe", "opt out", "opt-out", "remove me from your list", "take me off")):
        return "unsubscribe"
    if any(k in combined for k in ("out of office", "ooo", "automatic reply", "auto-reply", "on vacation", "away until")):
        return "oof"
    if any(k in combined for k in ("not interested", "no thanks", "no thank you", "stop emailing", "do not contact", "pass for now")):
        return "negative"
    if any(k in combined for k in ("interested", "sounds good", "let's chat", "lets chat", "book a call", "schedule", "send over", "tell me more", "happy to connect", "yes")):
        return "positive"
    return "neutral"


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


class LLMRouter:
    def __init__(self) -> None:
        self.settings = get_settings()

    def _is_configured(self) -> bool:
        provider = self.settings.llm_provider.lower()
        if provider == "anthropic":
            return bool(self.settings.llm_api_key.strip())
        base = self.settings.llm_base_url.strip()
        # Local Ollama without key or external OpenAI-compatible with key
        if not base:
            return False
        if "openai.com" in base or "openrouter.ai" in base or "nvidia.com" in base:
            return bool(self.settings.llm_api_key.strip())
        return True

    async def chat_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any] | None:
        if not self._is_configured():
            return None
        provider = self.settings.llm_provider.lower()
        try:
            async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                if provider == "anthropic":
                    headers = {
                        "x-api-key": self.settings.llm_api_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    }
                    base = self.settings.llm_base_url.rstrip("/") or "https://api.anthropic.com/v1"
                    resp = await client.post(
                        f"{base}/messages",
                        headers=headers,
                        json={
                            "model": self.settings.llm_model,
                            "max_tokens": 1024,
                            "system": system_prompt,
                            "messages": [{"role": "user", "content": user_prompt}],
                        },
                    )
                    if resp.status_code != 200:
                        return None
                    content = resp.json().get("content", [{}])[0].get("text", "")
                    return json.loads(_strip_json_fences(content))

                headers = {"Content-Type": "application/json"}
                if self.settings.llm_api_key.strip():
                    headers["Authorization"] = f"Bearer {self.settings.llm_api_key.strip()}"
                base = self.settings.llm_base_url.rstrip("/")
                resp = await client.post(
                    f"{base}/chat/completions",
                    headers=headers,
                    json={
                        "model": self.settings.llm_model,
                        "temperature": 0.2,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                if resp.status_code != 200:
                    return None
                content = resp.json()["choices"][0]["message"]["content"]
                return json.loads(_strip_json_fences(content))
        except Exception:
            return None

    async def embed_text(self, text: str) -> list[float]:
        emb_model = self.settings.embedding_model.strip()
        if emb_model and self.settings.llm_base_url.strip():
            try:
                headers = {"Content-Type": "application/json"}
                if self.settings.llm_api_key.strip():
                    headers["Authorization"] = f"Bearer {self.settings.llm_api_key.strip()}"
                async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                    resp = await client.post(
                        f"{self.settings.llm_base_url.rstrip('/')}/embeddings",
                        headers=headers,
                        json={"model": emb_model, "input": text[:8000]},
                    )
                    if resp.status_code == 200:
                        raw_vec = resp.json()["data"][0]["embedding"]
                        if isinstance(raw_vec, list) and len(raw_vec) > 0:
                            vec = [float(x) for x in raw_vec[:EMBEDDING_DIM]]
                            if len(vec) < EMBEDDING_DIM:
                                vec.extend([0.0] * (EMBEDDING_DIM - len(vec)))
                            norm = math.sqrt(sum(v * v for v in vec))
                            return [v / norm for v in vec] if norm > 0 else deterministic_hash_embedding(text)
            except Exception:
                pass
        return deterministic_hash_embedding(text)

    async def parse_icp_query(self, query: str) -> dict[str, Any]:
        sys_prompt = (
            "Extract B2B ICP search filters as strict JSON with keys: "
            "industries (list[str]), countries (list[str]), min_employee_count (int|null), "
            "max_employee_count (int|null), titles (list[str]), tech_stack (list[str]), keywords (list[str])."
        )
        llm_res = await self.chat_json(sys_prompt, query)
        if isinstance(llm_res, dict):
            llm_res.setdefault("industries", [])
            llm_res.setdefault("countries", [])
            llm_res.setdefault("titles", [])
            llm_res.setdefault("tech_stack", [])
            llm_res.setdefault("keywords", [])
            llm_res["parser"] = "llm"
            return llm_res
        return deterministic_parse_icp(query)

    async def generate_campaign_script(
        self,
        product_description: str,
        target_persona: str,
        tone: str = "consultative",
        steps_count: int = 3,
    ) -> list[dict[str, Any]]:
        sys_prompt = (
            "Return JSON with key 'steps' containing an array of cold outreach sequence steps. "
            "Each step must have integer 'step_order', integer 'delay_days', string 'subject_template', "
            "and string 'body_template' using {{first_name}}, {{company}}, {{title}} placeholders and spintax {a|b}."
        )
        user_prompt = (
            f"Product: {product_description}\n"
            f"Target persona: {target_persona}\n"
            f"Tone: {tone}\n"
            f"Number of steps: {steps_count}"
        )
        llm_res = await self.chat_json(sys_prompt, user_prompt)
        if isinstance(llm_res, dict) and isinstance(llm_res.get("steps"), list) and llm_res["steps"]:
            normalized: list[dict[str, Any]] = []
            for idx, step in enumerate(llm_res["steps"][:steps_count], start=1):
                normalized.append(
                    {
                        "step_order": int(step.get("step_order", idx)),
                        "delay_days": int(step.get("delay_days", 0 if idx == 1 else 3)),
                        "subject_template": str(step.get("subject_template") or "Quick question for {{company}}"),
                        "body_template": str(step.get("body_template") or ""),
                    }
                )
            return normalized

        templates = [
            {
                "step_order": 1,
                "delay_days": 0,
                "subject_template": "{Quick question|Idea} for {{first_name}} at {{company}}",
                "body_template": (
                    "{Hi|Hello} {{first_name}},\n\n"
                    f"Noticed your work as {{{{title}}}} at {{{{company}}}}. We built {product_description.strip()} "
                    f"specifically for {target_persona.strip()} teams looking to move faster without extra overhead.\n\n"
                    "{Open to a quick 10-minute chat|Worth sharing a 2-minute walkthrough} this week?"
                ),
            },
            {
                "step_order": 2,
                "delay_days": 3,
                "subject_template": "Re: {Quick question|Idea} for {{first_name}} at {{company}}",
                "body_template": (
                    "{{first_name}} — {bumping this briefly|following up} in case it got buried.\n\n"
                    f"Teams in your space use {product_description.strip()} to cut manual work and keep pipeline clean. "
                    "Should I send over a short summary?"
                ),
            },
            {
                "step_order": 3,
                "delay_days": 5,
                "subject_template": "Re: {{company}} + {next steps|closing the loop}",
                "body_template": (
                    "{Hi|Hey} {{first_name}},\n\n"
                    "Closing the loop here so I don't crowd your inbox. If improving results for "
                    f"{target_persona.strip()} becomes a priority at {{{{company}}}}, feel free to reply anytime."
                ),
            },
        ]
        while len(templates) < steps_count:
            n = len(templates) + 1
            templates.append(
                {
                    "step_order": n,
                    "delay_days": 4,
                    "subject_template": f"Re: Follow-up #{n} for {{{{company}}}}",
                    "body_template": (
                        f"Hi {{{{first_name}}}}, checking back once more on how {{{{company}}}} handles "
                        f"{product_description.strip()}."
                    ),
                }
            )
        return templates[:steps_count]

    async def classify_sentiment(self, subject: str, body_text: str, event_type: str = "reply") -> str:
        rule_result = deterministic_classify_sentiment(subject, body_text, event_type)
        if event_type in ("bounce", "oof", "unsubscribe") or rule_result != "neutral":
            return rule_result
        llm_res = await self.chat_json(
            "Classify the email reply sentiment as JSON {\"sentiment\": \"positive|neutral|negative|oof|unsubscribe|bounce\"}.",
            f"Subject: {subject}\n\n{body_text[:1500]}",
        )
        if isinstance(llm_res, dict):
            s = str(llm_res.get("sentiment", "")).lower()
            if s in ("positive", "neutral", "negative", "oof", "unsubscribe", "bounce"):
                return s
        return rule_result

    async def draft_inbox_reply(
        self,
        thread_subject: str,
        messages: list[dict[str, str]],
        contact_name: str | None = None,
        instructions: str | None = None,
    ) -> dict[str, str]:
        convo = "\n---\n".join(f"{m['direction']} ({m['from_email']}): {m['body_text'][:600]}" for m in messages[-5:])
        llm_res = await self.chat_json(
            "Draft a concise, helpful B2B email reply as JSON {\"draft_subject\": \"...\", \"draft_body\": \"...\"}.",
            f"Subject: {thread_subject}\nInstructions: {instructions or 'Be helpful and propose next steps.'}\n\n{convo}",
        )
        if isinstance(llm_res, dict) and llm_res.get("draft_body"):
            return {
                "draft_subject": str(llm_res.get("draft_subject") or f"Re: {thread_subject}"),
                "draft_body": str(llm_res["draft_body"]),
            }

        greeting = f"Hi {contact_name}," if contact_name else "Hi there,"
        sub = thread_subject if thread_subject.lower().startswith("re:") else f"Re: {thread_subject}"
        guidance = f" ({instructions.strip()})" if instructions else ""
        return {
            "draft_subject": sub,
            "draft_body": (
                f"{greeting}\n\n"
                f"Thanks for getting back to us{guidance}. Happy to share the details and walk through how it fits your workflow.\n\n"
                "Would Tuesday or Thursday work for a brief 15-minute call?"
            ),
        }
