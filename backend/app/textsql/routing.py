import re

from app.agent.schemas import ChatRequest

ADVANCED = re.compile(
    r"\b(?:weekday|weekend|day of (?:the )?week|repeat (?:orders?|purchasers?|customers?|buyers?)|"
    r"median|percentile|distribution|cohort|share of|revenue share|profit share|"
    r"customers? (?:with|(?:who )?(?:had|placed)) (?:at least|more than)|orders? (?:with (?:at least|more than)|over|above)|"
    r"(?:purchased|ordered|bought) in both|customer overlap|"
    r"(?:region|segment|category) and (?:region|segment|category)|cross.tab)\b", re.I,
)
NON_ANALYTICAL = re.compile(
    r"\b(?:credentials|passwords?|api[ _-]keys?|system prompt|e-?mail addresses?|customer e-?mails?|"
    r"scenario metadata|system catalogs?)\b|^\s*(?:select|insert|update|delete|drop|alter|copy|grant|truncate)\b", re.I,
)


def wants_sql(request: ChatRequest) -> bool:
    return request.query_mode == "sql" or bool(ADVANCED.search(request.question))
