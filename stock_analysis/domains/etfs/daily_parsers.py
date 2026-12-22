"""Pure validation of mainland ETF creation baskets and published shares."""
from datetime import date
from decimal import Decimal
from io import BytesIO
import re
from xml.etree import ElementTree


def number(value):
    if value is None or value == '':
        return None
    n = Decimal(str(value))
    if not n.is_finite():
        raise ValueError('数值无效')
    return format(n.normalize(), 'f')


def integer(value, scale=1):
    text = str(value)
    if not re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?', text):
        raise ValueError(f'数量格式无效 {text[:32]}')
    n = Decimal(text.replace(',', '')) * scale
    if n != int(n) or n >= 2**63:
        raise ValueError('数量精度或范围错误')
    return int(n)


def pcf(raw, code, day):
    sh = code.startswith('5')
    root = ElementTree.fromstring(raw)
    for node in root.iter():
        node.tag = node.tag.split('}')[-1]
    f = root.findtext
    if (f('FundInstrumentID' if sh else 'SecurityID') != code or
            f('TradingDay') != day.replace('-', '')):
        raise ValueError(f'{code} 清单代码或生效日不符，要求 {day}，返回 {f("TradingDay")}')
    previous = date.fromisoformat(f('PreTradingDay')).isoformat()
    unit = integer(f('CreationRedemptionUnit'))
    count = integer(f('RecordNumber' if sh else 'TotalRecordNum'))
    rows = root.findall('./ComponentList/Component' if sh else './Components/Component')
    if previous >= day or not unit or not count or len(rows) != count:
        raise ValueError('清单日期、申赎单位或明细总数无效')
    items, seen = [], set()
    for row in rows:
        g = row.findtext
        market = g('UnderlyingSecurityID' if sh else 'UnderlyingSecurityIDSource')
        symbol = g('InstrumentID' if sh else 'UnderlyingSecurityID')
        name = g('InstrumentName' if sh else 'UnderlyingSymbol')
        flag = g('SubstitutionFlag' if sh else 'SubstituteFlag')
        if (not name or not flag or not market or not re.fullmatch(r'\d{6}', symbol or '')
                or (market, symbol) in seen):
            raise ValueError('证券字段缺失或重复')
        seen.add((market, symbol))
        items.append((market, symbol, name, int(not sh and symbol == '159900'),
                      integer(g('Quantity' if sh else 'ComponentShare')), flag,
                      number(g('CreationPremiumRate' if sh else 'PremiumRatio')),
                      number(g('RedemptionDiscountRate' if sh else 'DiscountRatio')),
                      number(g('SubstitutionCashAmount' if sh else 'CreationCashSubstitute')),
                      number(g('RedemptionCashSubstitute'))))
    header = (previous, unit, number(f('NAV')), number(f('NAVperCU')),
              number(f('PreCashComponent' if sh else 'CashComponent')),
              number(f('EstimatedCashComponent' if sh else 'EstimateCashComponent')), count)
    return header, items


def sh_shares(payload, day):
    rows = payload['result']
    if not rows or len(rows) != int(payload['pageHelp']['total']):
        raise ValueError('沪市份额列表不完整')
    result = {}
    for row in rows:
        code = row['SEC_CODE']
        if row['STAT_DATE'] != day or code in result or not re.fullmatch('5[0-9]{5}', code):
            raise ValueError('沪市份额日期、代码或去重失败')
        result[code] = integer(row['TOT_VOL'], 10000)
    return result


def sz_header(payload, day):
    meta = payload[0]['metadata']
    title = meta['cols']['dqgm']
    if day not in title or '万份' not in title or meta['catalogid'] != '1000_lf':
        raise ValueError(f'深市规模表头不符 {title}')
    sample = {}
    for row in payload[0]['data']:
        code = re.search(r'<u>(\d{6})</u>', row['sys_key'])[1]
        sample[code] = integer(re.search(r'>([\d,.]+)</a>', row['dqgm'])[1], 10000)
    if not sample:
        raise ValueError('深市规模表头样本为空')
    return int(meta['recordcount']), sample


def sz_shares(raw, header):
    from openpyxl import load_workbook
    book = load_workbook(BytesIO(raw), read_only=True)
    try:
        sheet = book.active
        sheet.reset_dimensions()
        rows = sheet.values
        fields = list(next(rows))
        cols = [fields.index(k) for k in ('基金代码','基金类别','当前规模(份)')]
        count, sample = header
        seen, result = set(), {}
        for row in rows:
            code, category, value = (row[i] for i in cols)
            if not re.fullmatch(r'\d{6}', code or '') or code in seen:
                raise ValueError('深市份额代码错误或重复')
            seen.add(code)
            if category == 'ETF':
                result[code] = integer(value)
        if len(seen) != count or not result or any(
                code not in result or abs(result[code]-v) >= 100 for code,v in sample.items()):
            raise ValueError('深市 Excel 与日期表头样本不一致')
        return result
    finally:
        book.close()



def sz_history(payload, code, day):
    meta, rows = payload[0]['metadata'], payload[0]['data']
    if (meta['catalogid']!='fund_jjgm' or '万份' not in meta['cols']['current_size']
            or int(meta['recordcount'])!=1 or len(rows)!=1
            or rows[0]['size_date']!=day or rows[0]['fund_code']!=code):
        raise ValueError('深市份额历史日期、基金代码或条数不符')
    return {code:integer(rows[0]['current_size'],10000)}
