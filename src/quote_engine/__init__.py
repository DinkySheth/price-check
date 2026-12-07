"""Contract-aware order quote engine.

Prices orders from structured contract terms (a main agreement plus amendments),
market index series and order history. All money maths uses ``decimal.Decimal``.
"""

__version__ = "0.1.0"
