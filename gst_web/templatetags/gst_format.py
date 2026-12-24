from django import template

from gst_analysis_engine import analysis

register = template.Library()


@register.filter
def inr(value):
    return analysis.inr(value)


@register.filter
def pct(value):
    return analysis.pct(value)


@register.filter
def growth(value):
    return analysis.pct(value, signed=True)
