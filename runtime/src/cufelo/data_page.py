"""Shared reading layout for extracted facts and unmatched numeric references."""


def data_header(subject,metric,period,value):
    return '# '+metric+(' · '+period if period else '')+'\n\n对象：'+(subject or '未明确')+'；指标：'+metric+'；期间：'+(period or '未明确')+'。\n\n数值：'+value+'。\n\n'


def source_section(summary):
    return '### 数据来源\n\n'+summary+'\n\n'
