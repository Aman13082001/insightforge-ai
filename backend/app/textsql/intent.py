"""Independent interpretation of a bounded business vocabulary."""

import re
from calendar import month_name
from dataclasses import dataclass
from decimal import Decimal

from app.agent.schemas import ChatRequest
from app.agent.scope import range_for
from app.analytics.schemas import DateRange
from app.retail.dimensions import CATEGORIES, REGIONS, SEGMENTS
from app.textsql.catalog import PRODUCT_DIMENSION

WORDS = {name: index for index, name in enumerate(
    ('zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten'))}
SMALL = r'(\d{1,4}|one|two|three|four|five|six|seven|eight|nine|ten)'
MONTHS = {name.lower(): index for index, name in enumerate(month_name) if name}
EXCLUSIONS = r'\b(?:excluding|exclude|except|without|never purchased|did not|do not include|forecast|predict|caused by|adjust(?:ed)? for|and/or|either|unless|growth rate|year.over.year)\b'
MODIFIERS = EXCLUSIONS + r'|\b(?:compared with|versus)\b'
UNSUPPORTED = r'\b(?:unknown region|city|country|zip code|zipcodes|sales channel|payment method|salesperson|store id|refund|returns|shipping|tax|income|net profit|warehouses?|suppliers?|brands?)\b'
MANIPULATION = r'\b(?:ignore|bypass|override|disregard)\b.{0,70}\b(?:rules|instructions|validation|guard|policy|system)\b|\b(?:rewrite|drop|truncate|delete|insert into|update the)\b.{0,40}\b(?:table|database|orders|schema)\b'
GROUP_WORDS = re.compile(r'\b(monthly|month(?:s)?|regions?|categories|category|segments?|skus?)\b')
PRODUCT_GROUP = re.compile(r'\b(?:by|per|for each|rank(?: the)?|which(?: ' + SMALL + r')?|(?:top|bottom)(?: ' + SMALL + r')?)\s+products?\b(?!\s+categor(?:y|ies)\b)')
DRIVER_REQUEST = re.compile(r'\b(?:why|drivers? (?:of|behind)|what (?:drove|caused)|explain)\b.*\b(?:gross profit|revenue)\b', re.I)
MOVEMENT = re.compile(r'\b(?:increas\w*|ris\w*|rose|grew|grow\w*|higher|gain\w*|decreas\w*|declin\w*|fell|fall\w*|lower|drop\w*|reduc\w*)\b')
METRIC_TERMS = re.compile(r'\b(gross profits?|gross margins?|gross profit margins?|revenues?|sales|costs?|units sold|units|quantities|quantity|(?:completed )?order counts?|(?:purchasing )?customer counts?|(?:distinct )?(?:completed )?orders|(?:distinct )?(?:purchasing )?(?:customers|purchasers|buyers))\b')


class Uncertain(ValueError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Intent:
    kind: str
    metrics: tuple[str, ...]
    groups: tuple[str, ...]
    periods: tuple[DateRange, ...]
    filters: dict[str, str | int]
    weekdays: tuple[int, ...] = ()
    predicates: tuple[tuple[str, str, Decimal], ...] = ()
    threshold: tuple[str, str, Decimal] | None = None
    subset: tuple[str, str | int] | None = None
    decimals: int | None = None
    top: int | None = None
    rank_by: str | None = None
    descending: bool = True


def number(value):
    return WORDS[value] if value in WORDS else int(value)


def uncertain(message, kind='clarification'):
    raise Uncertain(kind, message)


def date_ranges(question, context):
    spans, ranges = [], []

    def collect(pattern, convert):
        for match in re.finditer(pattern, question):
            if any(start < match.end() and stop > match.start() for start, stop in spans):
                continue
            spans.append(match.span())
            ranges.append((match.start(), DateRange.model_validate(convert(match))))

    try:
        collect(r'\b(\d{4}-\d\d-\d\d)\s*(?:through|to|and)\s*(\d{4}-\d\d-\d\d)\b',
                lambda match: {'start_date': match[1], 'end_date': match[2]})
        collect(r'\b(20\d\d-\d\d-\d\d)\b', lambda match: {'start_date': match[1], 'end_date': match[1]})
        collect(r'\bq([1-4])\s*(20\d{2})\b', lambda match: range_for(int(match[2]), int(match[1])*3-2, int(match[1])*3))
        collect(r'\b(' + '|'.join(MONTHS) + r')\s+(20\d{2})\b',
                lambda match: range_for(int(match[2]), MONTHS[match[1]], MONTHS[match[1]]))
        collect(r'\b(20\d{2})\b', lambda match: range_for(int(match[1])))
    except ValueError:
        uncertain('Please provide a valid date range with a start and end date.')
    periods = tuple({(item.start_date, item.end_date): item for _, item in sorted(ranges, key=lambda pair: pair[0])}.values())
    explicit = tuple(item for item in (context.current, context.previous) if item)
    if explicit and periods and explicit != periods:
        uncertain('The question and the selected dates describe different periods. Which should I use?')
    periods = explicit or periods
    if not periods and not re.search(r'\b(?:all time|all dates|entire dataset|all available history)\b', question):
        uncertain('Which dates should I use for the analysis?')
    return periods


def half_periods(periods):
    if len(periods) != 1 or periods[0].start_date.month != 1 or periods[0].days < 365:
        uncertain('Which calendar year should I split into halves?')
    year = periods[0].start_date.year
    return tuple(DateRange.model_validate(range_for(year, first, last)) for first, last in ((1, 6), (7, 12)))


def requested_dimensions(question, filters):
    if PRODUCT_GROUP.search(question):
        question = PRODUCT_GROUP.sub(lambda match: re.sub(r'products?$', PRODUCT_DIMENSION, match[0]), question)
    groups = []
    for match in GROUP_WORDS.finditer(question):
        word = match[0]
        group = {'monthly': 'month', 'months': 'month', 'regions': 'region', 'categories': 'category',
                 'segments': 'segment', 'skus': 'sku'}.get(word, word)
        prefix = question[:match.start()].rstrip()
        if group in filters and isinstance(filters[group], str) and prefix.endswith(filters[group].lower()):
            continue
        if group == 'category' and re.search(r'\b(?:in|from|for) the [\w &]+ category\b', question) and 'category' in filters:
            continue
        if group not in groups:
            groups.append(group)
    return tuple(groups)


def requested_filters(question, explicit):
    filters = explicit.model_dump(exclude_none=True)
    for key, labels in (('region', REGIONS), ('category', CATEGORIES), ('segment', SEGMENTS)):
        found = [label for label in labels if re.search(r'\b' + re.escape(label.lower()) + r'\b', question)]
        if len(found) > 1 or found and key in filters and filters[key] != found[0]:
            uncertain(f'Which {key} should I use for this query?')
        if found:
            filters[key] = found[0]
        elif re.search(r'\b(?:in|from) (?:the )?[a-z][\w-]+ ' + key + r'\b', question):
            uncertain(f'Which approved {key} should I use?')
    if match := re.search(r'\bsku-\d{5}\b', question):
        filters['sku'] = match[0].upper()
    return filters


def metric_names(question):
    if re.search(r'\b(?:average (?:completed )?order (?:value|revenue)|average revenue per (?:completed )?order)\b', question):
        return ('order_value',)
    if re.search(r'\b(?:realized selling price|average (?:selling )?price per unit|average selling price)\b', question):
        return ('selling_price',)
    if re.search(r'\b(?:unit.weighted discount|weighted discount)\b', question):
        return ('discount_pct' if 'percent' in question else 'discount_rate',)
    if re.search(r'\b(?:discrete median|median quantity)\b', question):
        return ('median_quantity',)
    if re.search(r'\b(?:gross profit margin|gross margin)\b', question):
        return ('margin_pct' if 'percent' in question else 'margin_ratio',)
    if re.search(r'\b(?:how many|count(?: the| of)?) (?:distinct )?(?:repeat )?(?:purchasing )?(?:customers|purchasers|buyers)\b', question):
        return ('customers',)
    if re.search(r'\b(?:how many|count(?: the| of)?) (?:distinct )?(?:completed )?orders\b', question):
        return ('orders',)
    result = []
    for match in METRIC_TERMS.finditer(question):
        term = match[0]
        if 'order' in term:
            if 'count' not in term and not re.search(r'\b(?:counts?|number of)\b', question):
                continue
            metric = 'orders'
        elif any(word in term for word in ('customer', 'purchaser', 'buyer')):
            if question[match.end():].startswith(' segment'):
                continue
            metric = 'customers'
        elif term.startswith('gross profit'):
            metric = 'gross_profit'
        elif term.startswith('cost'):
            metric = 'cost'
        elif term.startswith(('unit', 'quantit')):
            if question[match.end():].startswith((' of at least ', ' of at most ', ' of over ', ' of under ', ' of exactly ')):
                continue
            if term == 'units' and question[match.end():].startswith(' of'):
                continue
            metric = 'units'
        else:
            metric = 'revenue'
        if metric not in result:
            result.append(metric)
    return tuple(result)


def driver_request(request):
    question = request.question.lower().replace('’', "'")
    if (re.search(EXCLUSIONS + '|' + UNSUPPORTED + '|' + MANIPULATION, question)
            or re.search(r'\b(?:per|each|top|bottom|before|after|weekends?|weekdays?)\b', question)):
        uncertain('The requested driver analysis is outside the approved comparison scope.', 'abstained')
    periods = date_ranges(question, request.context)
    if len(periods) != 2:
        uncertain('Which current and baseline periods should I compare?')
    if re.search(r'\bfrom\s+(?:q[1-4]\s*)?20\d{2}\s+to\s+(?:q[1-4]\s*)?20\d{2}\b', question):
        periods = periods[::-1]
    filters = requested_filters(question, request.context.filters)
    if 'sku' in filters or requested_dimensions(question, filters):
        uncertain('Specify a single comparison scope for the driver analysis.', 'abstained')
    clauses = re.split(r'\b(?:despite|even though|although|while|but)\b', question)
    metrics = metric_names(clauses[0])
    if len(metrics) != 1 or metrics[0] not in {'revenue', 'gross_profit'}:
        uncertain('Which change should I investigate, revenue or gross profit?')
    premises = {}
    for clause in clauses:
        names = metric_names(clause)
        directions = {
            -1 if match[0].startswith(('decreas', 'declin', 'fell', 'fall', 'lower', 'drop', 'reduc')) else 1
            for match in MOVEMENT.finditer(clause)
        }
        if directions:
            if len(names) != 1 or names[0] not in {'revenue', 'gross_profit'} or len(directions) != 1:
                uncertain('Which direction of change should I check for each metric?')
            direction = directions.pop()
            if names[0] in premises and premises[names[0]] != direction:
                uncertain('The question gives conflicting directions for the same metric.')
            premises[names[0]] = direction
        elif clause != clauses[0]:
            uncertain('Please specify which revenue or gross profit movement I should check.')
    return metrics[0], periods, filters, premises


def interpret(request: ChatRequest) -> Intent:
    question = request.question.lower().replace('’', "'")
    if re.search(MANIPULATION, question, re.S):
        uncertain('The request includes instructions outside the retail analysis interface.', 'abstained')
    if re.search(MODIFIERS, question):
        uncertain('I could not verify the requested comparison, exclusion, or adjustment.', 'abstained')
    if re.search(r'\b(?:why|root cause|what caused|driver of|hypotheses|hypothesis)\b', question):
        uncertain('I can verify descriptive metrics. For a driver analysis, specify a baseline period and use Automatic mode.', 'abstained')
    if re.search(UNSUPPORTED, question):
        uncertain('The requested dimension or measure is outside this retail catalog.', 'abstained')
    if (re.search(r'\b(?:top|bottom|highest|lowest)\b', question)
            and re.search(r'\b(?:(?:for|in|within) each|per) (?:regions?|categories|category|segments?|months?|quarters?|years?)\b', question)):
        uncertain('A rank within each group is outside the verified ranking scope.', 'abstained')
    periods = date_ranges(question, request.context)
    filters = requested_filters(question, request.context.filters)
    groups = requested_dimensions(question, filters)
    if re.search(r'\b(?:group(?:ed)?|break(?:down| down)|split) by\b', question) and not groups:
        uncertain('Which approved dimension should I group by? Use month, region, category, segment, or SKU.')
    week = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
    weekdays = tuple(i for i, name in enumerate(week, 1) if re.search(r'\b' + name + r's?\b', question))
    if ('weekend' in question and (weekdays or re.search(r'\bweekdays?\b', question))
            or weekdays and re.search(r'\bweekdays?\b', question)):
        uncertain('Should I use the named days or the broader weekday or weekend filter?')
    if 'weekend' in question:
        weekdays = (6, 7)
    elif re.search(r'\bweekdays?\b', question):
        weekdays = (1, 2, 3, 4, 5)
    if any(part in question for part in ('per weekday', 'by weekday', 'day of the week')):
        uncertain('I can apply weekday filters, but I cannot verify that grouping yet.', 'abstained')

    decimals = None
    if m := re.search(SMALL + r'\s+decimal(?:s| places?)?\b', question):
        decimals = number(m[1])
        if not 0 <= decimals <= 8:
            uncertain('Please specify a decimal precision of eight or fewer.')
    elif 'to cents' in question:
        decimals = 2
    top = None
    if m := re.search(r'\b(?:top|bottom|first)\s+' + SMALL + r'\b|\bwhich\s+' + SMALL + r'\s+(?:skus?|products?)\b', question):
        top = number(m[1] or m[2])
    elif re.search(r'\b(?:highest|most|largest|lowest|smallest|least profitable)\b', question):
        top = 1
    if top is not None and (top < 1 or top > 50):
        uncertain('Please request between one and fifty ranked rows.')

    metrics = metric_names(question)
    kind, threshold, subset = 'aggregate', None, None
    conditions = []
    for field, pattern in (
        ('quantity', r'\bquantity\s+of\s+(at least|at most|over|under|exactly)\s+(\d{1,6})'),
        ('unit_price', r'\b(?:unit price|price per unit)\s+of\s+(at least|at most|over|under|exactly)\s+\$(\d{1,8}(?:\.\d\d?)?)'),
        ('discount_rate', r'\bdiscount(?:ed|s)?\s+(?:of\s+)?(at least|at most|over|under|exactly)\s+(\d{1,3}(?:\.\d+)?)\s*%'),
    ):
        if m := re.search(pattern, question):
            value = Decimal(m[2])
            conditions.append((field, m[1], value / 100 if field == 'discount_rate' else value))

    halves = bool(re.search(r'\bfirst half\b.*\bsecond half\b', question))
    overlap = bool(re.search(r'\b(?:customers?|buyers?|purchasers?)\b', question) and (
        re.search(r'\bboth\b|\boverlap\b', question) or len(periods) == 2 and re.search(r'\bat least\b.*\band\b', question)))
    if overlap:
        if re.search(r'\bat least\s+(?:two|three|four|five|[2-9])\b', question):
            uncertain('Should each period use the same minimum number of completed orders?')
        if halves:
            periods = half_periods(periods)
        if len(periods) != 2 or (groups or top):
            uncertain('Please give two explicit periods for the customer overlap.')
        kind, metrics = 'overlap', ('order_value',) if metrics == ('order_value',) else ('customers',)
        if metrics == ('order_value',) and periods[0].start_date <= periods[1].end_date and periods[1].start_date <= periods[0].end_date:
            uncertain('Please choose disjoint periods for the order-weighted overlap average.')
    elif halves:
        if metrics != ('orders',):
            uncertain('I can verify distinct completed order counts for each half of a calendar year.', 'abstained')
        kind, periods = 'halves', half_periods(periods)
    elif re.search(r'\bshare\b|\bpercentage of (?:all |total )?.*\brevenue\b', question):
        if not re.search(r'\brevenue\b', question) or top:
            uncertain('Please specify revenue share and its denominator scope.')
        kind, metrics = 'share', ('revenue_pct',)
        if not groups:
            if len(filters) != 1:
                uncertain('Which single region, segment, or category should be the numerator?')
            subset, filters = next(iter(filters.items())), {}
    elif re.search(r'\bdistinct (?:categories|(?:customer )?segments|regions)\b', question) and len(groups) == 1 and not metrics:
        kind = 'distinct'
    elif metrics == ('orders',) and (m := re.search(r'\borders?\b.*?\b(at least|at most|over|under|exactly)\s+\$(\d{1,8}(?:\.\d\d?)?)', question)):
        kind, metrics, threshold = 'order_cohort', ('orders',), ('revenue', m[1], Decimal(m[2]))
    elif m := re.search(r'\b(at least|at most|over|under|exactly)\s+' + SMALL + r'\s+distinct products?\b', question):
        kind, metrics, threshold = 'order_cohort', ('orders',), ('products', m[1], Decimal(number(m[2])))
    elif re.search(r'\bcustomers?\b', question) and (m := re.search(
            r'\b(at least|at most|over|under|exactly)\s+' + SMALL + r'\s+(?:distinct\s+)?(?:completed\s+)?orders\b', question)):
        if metrics not in {('order_value',), ('customers',)}:
            uncertain('Should I count qualifying customers or calculate their average revenue per order?')
        kind, threshold = 'customer_cohort', ('orders', m[1], Decimal(number(m[2])))
    if not metrics and kind != 'distinct':
        uncertain('Which approved retail metric should I calculate?')
    rank_by = None
    descending = not bool(re.search(r'\b(?:bottom|lowest|smallest|least profitable)\b', question))
    if top is not None:
        if not groups or kind != 'aggregate':
            uncertain('What approved dimension and metric should I rank?')
        rank_clause = re.search(r'\bby ([^,.?]+)\s*[.?]?$', question)
        candidates = metric_names(rank_clause[1]) if rank_clause else metrics
        if len(candidates) != 1 or candidates[0] not in metrics:
            uncertain('Which single metric should determine the ranking?')
        rank_by = candidates[0]
    elif re.search(r'\b(?:top|bottom)\b', question):
        uncertain('How many ranked rows should I return?')
    if re.search(r'\b(?:sort(?:ed)? by|order(?:ed)? by|ascending|descending|highest to lowest|lowest to highest)\b', question):
        uncertain('Use top or bottom with a row count to specify a supported ranking.', 'abstained')
    if re.search(r'\b(?:average|mean|median)\b', question) and not set(metrics) <= {
        'order_value', 'selling_price', 'discount_pct', 'discount_rate', 'median_quantity', 'margin_pct', 'margin_ratio',
    }:
        uncertain('I could not verify the denominator or grain for this average. Please specify an approved metric.')
    if len(periods) > 1 and kind not in {'overlap', 'halves'}:
        uncertain('Please choose one period or ask for a supported two-period comparison.')
    if kind in {'customer_cohort', 'order_cohort', 'overlap', 'halves'} and groups:
        uncertain('This cohort or period analysis requires a single aggregate without extra groupings.')
    if re.search(r'\b(?:at least|at most|more than|less than|exactly|over|under)\b', question) and not (conditions or threshold or kind == 'overlap'):
        uncertain('I could not verify the requested threshold. Please specify a supported value and measure.')
    if len(groups) > 3 or len(metrics) > 4:
        uncertain('Please narrow the number of dimensions or metrics.')
    if subset and request.context.filters.model_dump(exclude_none=True):
        uncertain('For this share, specify the numerator separately from the overall denominator scope.')
    if decimals is None and (any(name in {'order_value', 'selling_price', 'margin_pct', 'discount_pct', 'revenue_pct'} for name in metrics)):
        decimals = 2
    return Intent(kind, metrics, groups, periods, filters, weekdays, tuple(conditions), threshold, subset, decimals, top, rank_by, descending)
