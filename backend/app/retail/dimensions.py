from typing import Literal, get_args

Region = Literal["North", "South", "East", "West"]
Category = Literal["Electronics", "Home & Kitchen", "Apparel", "Sports & Outdoors", "Beauty & Personal Care"]
REGIONS = get_args(Region)
CATEGORIES = get_args(Category)
SEGMENTS = ("Consumer", "Small Business", "Enterprise")
