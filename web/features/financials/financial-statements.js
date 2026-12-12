/* Financial analysis is a read-only view of the saved four-table source facts. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const scales = {'元':1, '万元':1e4, '亿元':1e8};
  const names = {fzb:'资产负债表',lrb:'利润表',llb:'现金流量表'};
  const amount = (item, selectedUnit='亿元') => {
    if (!item || item.value === null || item.value === undefined) return '待补';
    const value = item.unit === '元' ? item.value/scales[selectedUnit] : item.value;
    return value.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}) +
      (item.unit === '元' ? ' '+selectedUnit : ' '+item.unit);
  };
  const sourceName = item => item.statement_source === 'eastmoney:hk-f10-statements' ? '东财港股 ' : '新浪 ';
  const sourceText = item => !item ? '待补' : [item.source ? sourceName(item)+item.source : '',
    item.source_field || item.field, item.item_source ? '底层 '+item.item_source : '', item.period, item.method,
    item.formula, item.reason, item.note].filter(Boolean).join(' · ');
  const waterfallLabel = label => {
    const lines = {
      '其他营业损益（净额）':['其他营业损益','（净额）'],
      '营业外收支等净额':['营业外收支','等净额'],
      '少数股东损益归属':['少数股东','损益归属'],
      '非经常性损益净影响':['非经常性损益','净影响'],
      '扣非归母净利润':['扣非归母','净利润'],
      '营业净支出及损益':['营业净支出','及损益'],
      '其他净利润调整':['其他净利润','调整'],
      '期初现金及等价物':['期初现金及','现金等价物'],
      '期末现金及等价物':['期末现金及','现金等价物'],
      '经营净现金流':['经营活动','净现金流'],
      '投资净现金流':['投资活动','净现金流'],
      '筹资净现金流':['筹资活动','净现金流'],
    };
    return (lines[label] || (String(label).match(/.{1,6}/gu) || [''])).map(esc).join('<br>');
  };
  const waterfallTickFormat = (rows, divisor) => {
    let level=0,extent=0;
    for(const row of rows){level=row.measure==='absolute'?row.value/divisor:level+row.value/divisor;extent=Math.max(extent,Math.abs(level));}
    const decimals=extent>0?Math.min(20,Math.max(0,2-Math.floor(Math.log10(extent)))):0;
    return `,.${decimals}~f`;
  };
  const cashChangeText = (start,end,unit) => {
    if(start===null || end===null || start===undefined || end===undefined)return '';
    const change=end-start;
    const comparison=change===0?'期末与期初持平':`本期${change>0?'增加':'减少'} ${amount({value:Math.abs(change),unit:'元'},unit)}`+
      (start>0?`（${(Math.abs(change)/start*100).toFixed(2)}%）`:'');
    return `期初 ${amount({value:start,unit:'元'},unit)} → 期末 ${amount({value:end,unit:'元'},unit)}；${comparison}。`;
  };
  const meanings = {
    roe:'每100元归属于母公司股东的加权净资产，在所选期间创造多少元归母净利润，帮助了解股东资本的盈利能力。',
    assets:'公司账面上拥有的全部资产，包括现金、存货、厂房设备和对外投资等，帮助了解资产规模。',
    equity:'全部资产扣除全部负债后，账面上属于股东的部分。',
    liabilities:'公司尚需偿还或履行的债务和付款义务，包括借款、应付货款等。',
    leverage:'每100元资产对应多少元负债，帮助了解公司总体负债程度。',
    debt:'借款、债券和租赁等融资债务的账面金额，帮助了解融资负担。',
    debt_ratio:'每100元资产对应多少元融资债务，帮助了解资产对融资债务的覆盖情况。',
    gross_margin:'每100元营业收入扣除营业成本后，还剩多少元用于支付期间费用、税费并形成利润。',
    parent_net_margin:'每100元营业收入，最终形成多少元归属于母公司股东的净利润。',
    net_margin:'每100元营业收入，最终形成多少元包含少数股东损益的合并净利润。',
    cash_profit:'经营活动产生的净现金相当于合并净利润的多少，帮助观察利润的现金支持情况。',
    cash_after_capex:'经营活动产生的净现金，扣除购建厂房、设备等长期资产的支出后，还剩多少现金。',
    gross_profit:'营业收入扣除营业成本后的金额，还需要承担期间费用和税费等。',
    period_expenses:'销售、管理、研发和财务费用的合计，反映这些费用对利润的影响。',
    TOTASSET:'公司账面上拥有的全部资产，反映资产规模。',
    TOTLIAB:'公司尚需偿还或履行的全部债务和付款义务。',
    RIGHAGGR:'资产扣除负债后属于全体股东的账面权益。',
    TOTSHAREQUI:'资产扣除负债后属于全体股东的账面权益。',
    PARESHARRIGH:'合并股东权益中归属于母公司股东的部分，不包含少数股东权益。',
    MINYSHARRIGH:'在利润表中表示属于子公司其他股东的损益；在资产负债表中表示他们拥有的权益。',
    CURFDS:'账面现金、银行存款等资金；部分可能受限，并非全部可自由使用。',
    ACCORECE:'已确认销售但尚未收到的客户款项，需要结合回款和坏账风险观察。',
    NOTESRECE:'公司持有、尚未到期收款的商业票据。',
    NOTESACCORECE:'尚未收回的客户款项及相关票据合计。',
    RECFINANC:'按相应金融资产分类列示的应收票据等，可用于持有收款或转让融资。',
    PREP:'已提前支付给供应商、但尚未完成结算的采购款。',
    INVE:'尚未销售的商品、原材料、在产品等，需结合周转和跌价风险观察。',
    GOODWILL:'并购中购买价超过所取得可辨认净资产公允价值份额的部分，未来可能发生减值。',
    INTAASSET:'专利、土地使用权等没有实物形态的长期资产的账面金额。',
    EQUIINVE:'对联营、合营或子公司等长期股权投资的账面金额。',
    FIXEDASSENET:'厂房、机器设备等固定资产扣除折旧和减值后的账面金额。',
    FIXEDASSECLEATOT:'固定资产及相关清理项目的账面合计金额。',
    CONSPROG:'正在建设、尚未达到预定可使用状态的工程投入。',
    CONSPROGTOT:'在建工程等相关项目的账面合计金额。',
    SHORTTERMBORR:'通常需要在一年内偿还的借款。',
    SHORTTERMBDSPAYA:'公司发行、需要在短期内偿还的债券。',
    LONGBORR:'期限较长的借款；已重分类的一年内到期部分另行列示。',
    BDSPAYA:'公司发行、尚未偿还的债券账面金额。',
    DUENONCLIAB:'原属长期负债、将在一年内到期的部分，可能包含借款、债券和租赁等。',
    LEASELIAB:'租赁合同形成、尚未支付的租赁付款义务的账面金额；一年内到期部分通常另行列示。',
    NOTESPAYA:'公司开出票据、尚未向供应商等支付的款项。',
    ACCOPAYA:'已采购商品或服务但尚未向供应商支付的款项。',
    NOTESACCOPAYA:'应付票据和应付账款合计，通常与采购结算有关。',
    CONTRACTLIAB:'已经收取或应收客户对价，但还需要向客户交付商品或服务的义务。',
    ADVAPAYM:'提前收到客户的款项，后续通常需要交付商品或服务。',
    COPEWORKERSAL:'应向员工支付、尚未结清的薪酬等。',
    TAXESPAYA:'按税法等规定应缴、尚未结清的税费。',
    LONGPAYA:'除长期借款和应付债券等以外的长期应付款，不能全部视为有息债务。',
    LONGPAYATOT:'长期应付款相关项目的合计，是否有息需要查看明细。',
    BIZINCO:'销售商品、提供服务等业务确认的收入，不等于已经收到的现金。',
    BIZTOTINCO:'营业收入及适用行业利息、保费等收入项目的合计，具体组成随行业而异。',
    BIZCOST:'与营业收入对应的商品或服务成本，不包含全部期间费用。',
    BIZTOTCOST:'营业成本、期间费用等项目的合计，不能直接代替营业成本计算毛利率。',
    BIZTAX:'经营业务相关的税金及附加，不等于所得税费用。',
    SALESEXPE:'销售和推广商品、服务发生的费用。',
    MANAEXPE:'组织和管理公司经营发生的费用。',
    DEVEEXPE:'当期计入损益的研发费用，不等于全部研发现金投入。',
    FINEXPE:'筹集资金等形成的净费用；负数可能表示利息收入等超过相关支出。',
    PERPROFIT:'营业收入扣除相关成本费用，并计入营业相关收益和损失后的利润。',
    OPERPROFIT:'营业相关收入、成本费用及收益损失形成的利润。',
    TOTPROFIT:'扣除所得税前的利润，包括营业利润和营业外收支。',
    INCOTAXEXPE:'当期确认的所得税费用，不等于当期实际缴纳的所得税现金。',
    INCOTAX:'当期确认的所得税费用。',
    NETPROFIT:'扣除所得税后的合并利润，包含属于少数股东的部分。',
    PARENETP:'合并净利润中属于母公司股东的部分，包含非经常性损益。',
    NETPARECOMPPROF:'合并净利润中属于母公司股东的部分，包含非经常性损益。',
    NPCUT:'从归母净利润中扣除非经常性损益后的利润，帮助观察较常规的盈利表现。',
    OTHERINCO:'按会计规定计入其他收益的金额，可能包括政府补助等。',
    INVEINCO:'投资产生的损益，不等于当期实际收到的投资现金。',
    VALUECHGLOSS:'相关资产或负债公允价值变动形成的损益，可能尚未实现现金收支。',
    CREDITIMPLOSSEPROFIT:'对信用损失风险确认的损益，需按报表正负号判断对利润的影响。',
    ASSEIMPALOSSPROFIT:'资产发生减值等形成的损益，需按报表正负号判断对利润的影响。',
    ASSETSDISLINCO:'出售或处置相关资产形成的损益，不等于收到的全部处置现金。',
    NONOREVE:'与日常经营活动没有直接关系的收入。',
    NONOEXPE:'与日常经营活动没有直接关系的支出。',
    MANANETR:'销售、采购、员工薪酬和税费等经营收付款相抵后的净现金。',
    INVNETCASHFLOW:'投资回收和资产处置等收款，减去购建资产和对外投资等付款后的净现金。',
    FINNETCFLOW:'借款、发行权益等收到的现金，减去还款、分红等支付的现金后的净额。',
    ACQUASSETCASH:'购建固定资产、无形资产和其他长期资产实际支付的现金，作为本页资本支出。',
    LABORGETCASH:'销售商品和提供服务实际收到的现金，可能包含以前期间收入的回款。',
    LABOPAYC:'购买商品和接受服务实际支付的现金。',
    PAYWORKCASH:'支付给员工及为员工支付的现金。',
    PAYTAX:'实际支付的各项税费现金。',
    BIZCASHINFL:'经营活动收到的现金合计，尚未扣除经营付款。',
    BIZCASHOUTF:'经营活动支付的现金合计。',
    INVCASHINFL:'收回投资、投资收益和资产处置等收到的现金合计，可能含本金回收。',
    INVCASHOUTF:'购建长期资产和对外投资等支付的现金合计，不全部属于本页Capex。',
    INVPAYC:'对外投资实际支付的现金。',
    RECEFROMLOAN:'取得借款实际收到的现金，不属于经营收入。',
    DEBTPAYCASH:'偿还债务本金实际支付的现金。',
    DIVIPROFPAYCASH:'分配股利、利润或偿付利息支付的现金。',
    FINCASHINFL:'筹资活动收到的现金合计。',
    FINCASHOUTF:'筹资活动支付的现金合计。',
    CHGEXCHGCHGS:'汇率变动对现金及现金等价物折算金额的影响。',
    EXCHCHGCASHEFFE:'汇率变动对现金及现金等价物折算金额的影响。',
    CASHNETR:'期末现金及现金等价物相较期初增加或减少的金额。',
    CASHEQUINETINCR:'期末现金及现金等价物相较期初增加或减少的金额。',
    INICASHBALA:'所选期间开始时的现金及现金等价物余额。',
    CASHEQUIOPENBALA:'所选期间开始时的现金及现金等价物余额。',
    FINALCASHBALA:'所选期间结束时的现金及现金等价物余额，与货币资金口径不同。',
    CASHEQUFINBALA:'所选期间结束时的现金及现金等价物余额，与货币资金口径不同。',
  };
  const labelMeanings = {
    '一年内到期的非流动资产':'原按长期资产列示、预计在未来一年或一个营业周期内收回或处置的部分；具体项目可能包括长期应收款、债权投资等，应结合附注确认构成。',
    '一年内到期的非流动负债':'原按长期负债列示、将在未来一年或一个营业周期内偿还的部分；可能包括借款、债券或租赁负债，具体构成以附注为准。',
    '累计折旧':'固定资产自投入使用以来已计提的折旧累计额，通常作为固定资产原值的抵减项；它是累计金额，不是本期折旧费用。',
    '累计摊销':'无形资产自可供使用以来已计提的摊销累计额，通常冲减无形资产原值；它不是本期摊销费用。',
    '固定资产原价':'固定资产取得或建造时确认的原始成本，尚未扣除累计折旧和减值准备。',
    '固定资产净额':'固定资产原价扣除累计折旧及减值准备后的账面金额。',
    '应收利息':'按权责发生制已确认、尚未收到的利息款项。',
    '应收股利':'已确认应收取、尚未收到的现金股利或利润分配。',
    '其他应收款':'除单列应收项目外的其他暂付款、押金、保证金或往来款；具体对象和可收回性需查看附注。',
    '其他应付款':'除单列应付项目外的其他暂收款和应付款；具体对象、期限及是否计息需查看附注。',
    '长期应收款':'预计在一年或一个营业周期后收回的应收款项，需结合合同期限及减值情况判断回收风险。',
    '长期待摊费用':'已经发生、预计在多个会计期间受益并分期摊销的支出。',
    '递延所得税资产':'因可抵扣暂时性差异或可弥补亏损等形成、未来可能抵减所得税的金额；确认以未来有足够应纳税所得额为前提。',
    '递延所得税负债':'因应纳税暂时性差异等形成、未来可能增加所得税的金额。',
    '预计负债':'因或有事项等形成、金额或时间存在不确定性的现时义务估计数。',
    '资产减值准备':'针对相关资产预计无法收回部分计提的减值金额；具体对应资产及变动需查看附注。',
    '坏账准备':'对预计无法收回的应收款项计提的损失准备。',
    '合同资产':'已向客户转让商品或服务、但收款权仍取决于后续条件的权利；不同于无条件应收账款。',
    '使用权资产':'承租人因租赁合同取得、在租赁期内使用标的资产的权利所确认的资产。',
    '资本公积':'主要反映股东投入中超出注册资本的部分及其他按准则计入资本公积的权益变动。',
    '盈余公积':'按规定或公司决议从税后利润中提取、留存在公司的权益。',
    '未分配利润':'历年实现利润扣除弥补亏损、提取公积及利润分配后的累计余额。',
    '实收资本':'股东实际投入并登记为注册资本的金额。',
    '股本':'股份有限公司已发行股份对应的注册资本金额。',
    '库存股':'公司已回购但尚未注销或转让的本公司股份成本，通常抵减所有者权益。',
    '其他综合收益':'按会计准则直接计入权益、尚未转入当期损益的利得或损失累计额。',
    '营业外收入':'不属于日常经营活动的收入，具体项目应查看附注。',
    '营业外支出':'不属于日常经营活动的支出，具体项目应查看附注。',
    '资产处置收益':'处置非流动资产等形成的损益，不等于处置收到的全部现金。',
    '其他收益':'按会计准则计入当期损益的其他收益，可能包括政府补助等，具体内容以附注为准。',
    '公允价值变动收益':'按公允价值计量项目的账面价值变动计入当期损益的金额，可能尚未实现现金收支。',
    '信用减值损失':'按预期信用损失等规则确认的应收款项、贷款等信用风险损失，正负号决定其对利润的影响方向。',
    '资产减值损失':'存货、固定资产、商誉等资产确认的减值损失，具体资产类别以附注为准。',
    '销售商品、提供劳务收到的现金':'客户实际支付的销售及服务款，可能包含以前期间确认收入的回款，也可能包含预收款。',
    '购买商品、接受劳务支付的现金':'为采购商品和接受服务实际支付的现金，付款时间可能与成本费用确认期间不同。',
    '支付给职工以及为职工支付的现金':'实际支付给员工及代员工承担的现金，包含工资、奖金和相关支出。',
    '支付的各项税费':'本期实际缴纳的各项税费现金，与利润表确认的税费金额和所得税费用口径不同。',
    '取得借款收到的现金':'公司本期实际取得借款收到的资金，属于筹资现金流，不是营业收入。',
    '偿还债务支付的现金':'本期实际偿还借款等债务本金的现金，不含所有利息及其他融资费用。',
    '购建固定资产、无形资产和其他长期资产支付的现金':'为购建或取得长期经营资产实际支付的现金；不含全部投资活动支出，也不等同折旧或资本化金额。',
    '分配股利、利润或偿付利息支付的现金':'本期实际支付的股利、利润及利息现金，具体组成应结合附注和公司公告判断。',
    '收回投资收到的现金':'收回投资本金等实际收到的现金，不等于投资收益。',
    '取得投资收益收到的现金':'本期实际收到的股利、利息等投资回报现金，不等于利润表确认的全部投资收益。',
    '预提费用':'已经计入本期成本费用、但尚未支付的款项，通常在以后期间结算。',
    '应付工资':'已经由员工提供劳动、但尚未支付的工资薪酬；通常并入应付职工薪酬。',
    '应付职工薪酬':'因员工已提供劳动而形成、尚未支付的工资、奖金、福利及相关薪酬义务。',
    '预付账款':'已经支付给供应商、但商品或服务尚未收到或结算的款项。',
    '预付款项':'已经支付或应支付给供应商、但尚未通过收货或服务完成结算的款项。',
    '预收账款':'已收到客户款项、但尚未完成交货或服务的余额；新准则下常由合同负债列示。',
    '递延收益':'因政府补助等形成、将在满足条件或受益期间逐步计入损益的待确认金额。',
    '委托贷款及委托投资':'公司受托人安排或委托开展的贷款、投资余额；权利义务及风险承担需看合同和附注。',
    '拆出资金':'向其他金融机构拆借的资金，属于金融资产配置，需结合对手方和期限看流动性及信用风险。',
    '存放同业款项':'存放在其他银行或金融机构的资金，反映金融企业同业资金运用。',
    '存放中央银行款项':'存放于中央银行的资金，可能含法定或受限准备金，不能全部视作可自由使用现金。',
    '结算备付金':'为证券交易清算交收存放在登记结算机构的资金，通常有特定用途。',
    '代理买卖证券款':'证券公司代理客户买卖证券收到、需按客户交易结算的资金，不是公司自有收入。',
    '代理承销证券款':'证券承销业务中代收、待划付给发行人或投资者的款项。',
    '衍生金融资产':'衍生工具公允价值为正形成的资产，价值随标的价格、利率或汇率变化。',
    '衍生金融负债':'衍生工具公允价值为负形成的义务，金额会随标的价格、利率或汇率变化。',
    '存货跌价准备':'预计存货可变现净值低于成本时确认的减值准备，通常冲减存货账面价值。',
    '固定资产减值准备':'固定资产可收回金额低于账面价值时确认的累计减值，冲减固定资产账面价值。',
    '减:累计折旧':'固定资产自投入使用以来累计计提的折旧，是固定资产成本的抵减项，并非本期折旧费用。',
    '减：累计折旧':'固定资产自投入使用以来累计计提的折旧，是固定资产成本的抵减项，并非本期折旧费用。',
    '累计折旧':'固定资产自投入使用以来累计计提的折旧，是固定资产成本的抵减项，并非本期折旧费用。',
    '固定资产净值':'固定资产原价扣除累计折旧后的余额；是否扣除减值准备按报表列示口径确定。',
    '固定资产清理':'处置、报废或毁损固定资产时尚未结清的账面净额及相关收支。',
    '固定资产及清理合计':'固定资产净额与固定资产清理项目的合计列示。',
    '在建工程':'尚未达到预定可使用状态的工程项目累计投入，转固后通常转入固定资产。',
    '工程物资':'为在建工程购入、尚未领用的专用材料和设备。',
    '投资性房地产':'为赚取租金、资本增值或两者兼有而持有的房地产，不包括自用房地产。',
    '油气资产':'油气开采企业用于勘探、开发和生产的油气相关长期资产。',
    '生产性生物资产':'为产出农产品、提供劳务或出租而持有的生物资产，如产畜和经济林木。',
    '公益性生物资产':'以防护、环境保护等公益目的持有的生物资产，通常不以直接出售获利为目的。',
    '使用权资产':'承租人因租赁合同取得、在租赁期内使用标的资产的权利所确认的资产。',
    '保险合同准备金':'保险公司按保险合同承担的未来赔付、给付等义务计提的准备金额。',
    '存入保证金':'交易对手或客户存入、公司负有返还义务的保证金。',
    '存出保证金':'公司为交易、结算或履约存放给其他机构的保证金，需按约定收回。',
    '应付分保账款':'保险公司因分保业务应付给再保险人的款项。',
    '应收分保账款':'保险公司按分保合同应向再保险人收取的款项。',
    '应收分保合同准备金':'按分保合同可向再保险人摊回的保险合同准备金。',
    '买入返售金融资产':'按约定未来返售而买入金融资产形成的短期融出资金，实质与融资交易相关。',
    '卖出回购金融资产款':'按约定未来回购资产而融入的资金，属于有期限的融资负债。',
    '其他债权投资':'以公允价值计量且变动计入其他综合收益的债权类投资，利息及信用减值仍影响当期损益。',
    '其他权益工具投资':'指定为以公允价值计量且变动计入其他综合收益的非交易性权益投资。',
    '以摊余成本计量的金融资产':'以收取合同现金流为主要目标、按实际利率法计量并考虑信用减值的金融资产。',
    '可供出售金融资产':'旧会计准则下的金融资产分类，具体性质及现行列报对应项目需结合报告期间和附注核对。',
    '以公允价值计量且其变动计入其他综合收益的金融资产':'按公允价值计量、变动计入其他综合收益的金融资产，分类和后续损益处理取决于资产性质。',
    '永续债':'无固定到期日或具有续期条款的债券工具；报表列为负债还是权益取决于合同条款和会计判断。',
    '优先股':'在股利分配或剩余财产分配上具有优先权的股份，具体权益属性取决于合同条款。',
    '一般风险准备':'金融企业按规定从利润中提取、用于弥补风险损失的权益类准备。',
    '预计流动负债':'预计在短期内结算、但金额或发生时间存在不确定性的义务。',
    '预计非流动负债':'预计在一年或一个营业周期后结算、但金额或发生时间存在不确定性的义务。',
    '发行存款证':'金融企业发行存款凭证吸收资金形成的偿付义务。',
    '客户存款(吸收存款)':'银行吸收客户存款形成的偿付义务，是银行主要资金来源之一。',
    '吸收存款及同业存放':'吸收客户存款和其他金融机构存放资金形成的负债。',
    '发放贷款及垫款净额':'向客户提供贷款或垫款扣除相关损失准备后的账面余额，需结合逾期和减值情况评估信用风险。',
    '已赚保费':'保险公司按保险责任已提供的期间确认的保费收入，不等于当期收到的全部保费。',
    '净利息收入':'利息收入扣除利息支出后的净额，是银行等金融企业利差业务的主要收入指标。',
    '手续费及佣金净收入':'手续费及佣金收入扣除相关支出后的净额，反映中间业务收益。',
    '赔付支出净额':'保险赔款及给付支出扣除摊回部分后的金额。',
    '提取保险合同准备金净额':'本期保险合同准备金计提变动扣除摊回等影响后的金额，体现未来赔付义务变化。',
    '基本每股收益':'归属于普通股股东的净利润按加权平均普通股股数计算的每股收益。',
    '稀释每股收益':'考虑可转债、期权等潜在普通股可能增加股数后计算的每股收益。',
    '综合收益总额':'净利润加上其他综合收益后的总额。',
    '归属于母公司所有者的综合收益总额':'综合收益中归属于母公司股东的部分。',
    '归属于少数股东的综合收益总额':'综合收益中归属于子公司其他股东的部分。',
    '现金及存放中央银行款项':'现金及存放中央银行的资金，金融机构存款可能受到准备金或结算用途限制。',
    '客户贷款及垫款净减少额':'客户贷款及垫款回收超过新增投放形成的净现金流入；净增加时则表现为资金占用。',
    '客户贷款及垫款净增加额':'新增客户贷款及垫款超过回收额形成的净现金流出，反映贷款投放占用资金。',
    '客户存款和同业存放款项净增加额':'客户及同业存款增加超过减少的净额，通常形成金融企业现金流入。',
    '处置子公司及其他单位收到的现金':'出售子公司或其他经营单位实际收到的现金净额，需同时关注丧失控制时转出的现金。',
    '处置固定资产、无形资产及其他资产而收到的现金':'出售或处置长期资产收到的现金，不等同于处置损益。',
    '增加在建工程所支付的现金':'为在建工程建设实际支付的现金，属于长期资产投资支出。',
    '支付的其他与经营活动有关的现金':'无法归入经营活动单列项目的其他经营付款，具体项目需查附注。',
    '收到其他与经营活动有关的现金':'无法归入经营活动单列项目的其他经营收款，具体项目需查附注。',
    '收到的税费返还':'实际收到的税费返还现金，与当期确认的税费收益或应收退税金额不一定相同。',
    '支付利息、手续费及佣金的现金':'金融企业本期实际支付的利息、手续费及佣金现金。',
    '贴现收到的现金':'办理票据贴现实际收到的资金，通常伴随票据转让或融资安排。',
    '贴现支付的现金':'票据贴现或相关业务中实际支付的现金，具体业务背景需结合金融企业附注。',
    '收到原保险合同保费取得的现金':'保险公司销售原保险合同实际收到的保费现金，可能与当期已赚保费不同。',
    '收到再保险业务现金净额':'再保险业务现金收支相抵后的净流入，具体收付组成需查附注。',
    '支付原保险合同赔付款项的现金':'保险公司因原保险合同理赔实际支付的现金。',
    '保户储金及投资款净增加额':'保险客户储金或投资型合同资金流入超过给付、退还形成的净额。',
    '回购业务资金净增加额':'回购交易融入资金超过偿还金额形成的净流入。',
    '外币报表折算差额':'将境外经营财务报表折算为本位币产生、计入其他综合收益的累计汇率差额。',
    '拟分配现金股利':'已拟定分配但在报告日尚未完成支付的现金股利金额，是否形成负债依决议时点和会计口径而定。',
    '未确认的收益':'按报表列报尚未满足确认条件、暂未计入当期损益的收益余额，具体项目需结合附注。',
    '未确定的投资损失':'按来源报表列示、尚未确认或分摊的投资损失项目，需查看附注了解投资对象和确认限制。',
    '待处理流动资产损益':'尚待核实或审批处理的流动资产盘盈、盘亏等损益，不应视为正常经营项目。',
  };
  const inferredMeaning = item => {
    const label=String(item?.label || '该项目').replace(/^其中[:：]\s*/,''), source=item?.item_source;
    if(source==='fzb'){
      if(/应收|预付|存出|拆出|发放|贷款|垫款/.test(label))return `“${label}”代表公司尚待收回、结算或使用的资金／债权；回收时间、交易对手和减值准备决定其实际流动性与风险。`;
      if(/应付|借款|债券|拆入|吸收存款|存入|递延所得税负债|预计负债/.test(label))return `“${label}”代表公司需要偿还、支付或履行的义务；期限、是否计息及具体交易对象应结合附注判断。`;
      if(/资本|股本|公积|储备|未分配利润|库存股|综合收益|股东权益/.test(label))return `“${label}”是所有者权益的组成或调整项目，反映股东投入、历年留存成果或其他直接计入权益的变动。`;
      if(/固定资产|无形资产|在建工程|工程物资|使用权资产|商誉|长期投资|长期应收|递延所得税资产/.test(label))return `“${label}”属于长期资产项目，账面金额受取得成本、折旧／摊销、减值及处置影响；具体构成需看附注。`;
      if(/其中[:：]|减[:：]?/.test(item?.label || ''))return `这是“${label}”对应报表项目的分项或抵减项，用于说明合计构成；不要在合计之外重复加总。`;
    }
    if(source==='lrb'){
      if(/收入|收益|利息收入|手续费/.test(label))return `“${label}”是本期按会计准则确认的收入或收益项目；确认金额与实际收款可能因应收、递延或结算时间而不同。`;
      if(/费用|支出|成本|损失|赔付|退保/.test(label))return `“${label}”是本期确认的成本、费用或损失项目，会减少相应利润；列报金额与本期实际支付现金可能不同。`;
      if(/利润|净利|每股收益/.test(label))return `“${label}”是按报表口径汇总形成的盈利结果；需结合其归属对象、扣除项目和报告期间理解。`;
      if(/综合收益/.test(label))return `“${label}”反映净利润与其他综合收益的合计或归属部分，包含尚未计入当期净利润的权益变动。`;
      if(/提取|分配|转入|补亏/.test(label))return `“${label}”反映利润分配、储备提取或权益结转事项，不是新增营业收入；具体影响按报表列示方向理解。`;
    }
    if(source==='llb'){
      const flow=/收到|收回|取得|处置|减少/.test(label)?'流入':/支付|偿还|购建|增加/.test(label)?'流出':'变动';
      if(/净增加|净减少|净额/.test(label))return `“${label}”是相关金融业务收付抵销后的净${flow==='流入'?'流入':flow==='流出'?'流出':'变动'}，不能代表其中单项收款或付款总额。`;
      if(/存款|借款|拆入|拆出|贷款|垫款|回购/.test(label))return `“${label}”反映金融业务资金的${flow}或余额变动，主要对应存放、吸收、拆借或信贷投放；应结合金融企业业务性质及附注理解。`;
      if(/收到|收回|取得|处置/.test(label))return `“${label}”记录本期${label}的现金金额；它反映现金实际收付，不必与利润表收入或投资收益同期间、同金额。`;
      if(/支付|偿还|购建|增加/.test(label))return `“${label}”记录本期${label}的现金金额；它反映现金实际支付，不必与利润表费用或资产确认金额同期间、同金额。`;
      return `“${label}”是现金流量表列示的现金变动项目；该项目归属的活动和收付口径以报表列示为准，细分构成请查附注。`;
    }
    return `“${label}”是原报表单独列示的会计项目；名称说明其列报类别，具体交易构成和确认条件需结合财报附注。`;
  };
  const meaningText = (item,key) => meanings[key] || (item?.field==='MINYSHARRIGH'?(item.item_source==='fzb'?'合并子公司中属于其他股东的权益，不属于母公司股东。':'合并净利润中属于子公司其他股东的损益。'):meanings[item?.field]) || labelMeanings[String(item?.label || '').trim()] || inferredMeaning(item);
  Object.assign(meanings,{
    OTHERCURRASSE:'除单列项目以外的其他流动资产，具体组成需查财报附注。',
    OTHERNONCASSE:'除单列项目以外的其他非流动资产，具体组成需查财报附注。',
    OTHERCURRELIABI:'除单列项目以外的其他流动负债，不能全部视为有息债务。',
    OTHERNONCLIABI:'除单列项目以外的其他非流动负债，具体义务需查财报附注。',
    TOTCURRASSET:'通常在正常营业周期内变现、出售或耗用的资产等流动资产的合计。',
    TOTALNONCASSETS:'除流动资产以外的长期资产合计。',
    TOTALCURRLIAB:'通常在正常营业周期内或短期内需要结清的负债合计。',
    TOTALNONCLIAB:'除流动负债以外的长期负债合计。',
    CASHCENBANK:'银行等存放在中央银行的款项，可能包括不能自由动用的准备金。',
    PLAC:'拆出给其他金融机构的资金，主要用于观察金融企业资金运用。',
    FINCOSTSPAIDCASH:'按来源科目列示的资金运用金额，具体交易性质需结合财报附注。',
    LENDANDLOANCUST:'向客户发放贷款和垫款形成的资产，需结合信用风险观察。',
    LENDANDLOAN:'向客户发放贷款和垫款形成的资产，需结合信用风险观察。',
    LOANADVANCES:'向客户发放贷款和垫款形成的资产，需结合信用风险观察。',
    TRADFINASSET:'按公允价值计量、变动计入损益的金融资产，金额可能随市场波动。',
    HOLDINVEDUE:'按来源会计分类列示的持有至到期投资账面金额。',
    CLIEDEPO:'客户等存入的款项，是金融企业需要偿还的负债。',
    DEPOSIT:'客户等存入的款项，是金融企业需要偿还的负债。',
    FDSBORR:'从其他金融机构等拆入的资金，属于融资负债。',
    NETINTEINCO:'利息收入扣除利息支出后的净额，反映金融企业利息业务收入。',
    NETPOUNINCO:'手续费及佣金收入扣除相关支出后的净额。',
    NETINVINCO:'投资业务形成的净收益，具体组成以报表附注为准。',
    EARNPREM:'按保险业务会计口径确认的已赚保费，不等于当期全部保费收款。',
    ASSEIMPALOSS:'资产减值对当期损益的影响，需结合来源正负号判断。',
  });
  const calculationText = (item,unit,key) => {
    const inputs=item?.inputs || [];
    if(!inputs.length)return '';
    const v=inputs.map(x=>x.value),n=inputs.map(x=>amount(x,unit));
    if(key==='debt')return '有效分项合计：'+inputs.filter(x=>x.value!==null).map(x=>amount(x,unit)).join(' ＋ ')+(v.some(x=>x!==null)?' ＝ '+amount(item,unit):'全部缺失，无法计算');
    if(v.some(x=>x===null||x===undefined))return '所需计算／核对值缺失，无法完整代入公式。';
    if(['leverage','debt_ratio','parent_net_margin','net_margin','cash_profit'].includes(key))return v[1]>0?`代入公式：${n[0]} ÷ ${n[1]} × 100% ＝ ${(v[0]/v[1]*100).toFixed(2)}%`:'分母非正，不计算比率。';
    if(key==='gross_margin')return v[0]>0?`代入公式：（${n[0]} − ${n[1]}） ÷ ${n[0]} × 100% ＝ ${((v[0]-v[1])/v[0]*100).toFixed(2)}%`:'营业收入非正，不计算毛利率。';
    if(['cash_after_capex','gross_profit','equity'].includes(key))return `${key==='equity'?'核对公式':'代入公式'}：${n[0]} − ${n[1]} ＝ ${amount({value:v[0]-v[1],unit:inputs[0].unit},unit)}`;
    return '';
  };
  const originText = item => !item ? '该期间无适用资料' : [
    item.source ? sourceName(item).trimEnd()+({gjzb:'关键指标',fzb:'资产负债表',lrb:'利润表',llb:'现金流量表'}[item.source] || item.source) : '',
    item.field ? '字段 '+(item.source_field || item.field) : '',item.item_source?'底层表 '+item.item_source:'',
    item.method,item.baseline_source?'差分基期资料来源 '+item.baseline_source:'',
  ].filter(Boolean).join(' · ') || '该期间无适用资料';
  const inputHTML = (item,unit) => (item?.inputs || []).map(x=>`<li>${esc(x.label)}：${esc(amount(x,unit))}（${esc(x.period || '报告期待补')}）${x.reason?' · '+esc(x.reason):''}${x.inputs?`<ul>${inputHTML(x,unit)}</ul>`:''}</li>`).join('');
  const actualSources = item => {
    const origins=new Map();
    const visit=x=>{
      if(!x)return;
      if(x.source || x.field){
        const key=[x.source,x.item_source,x.method,x.baseline_source].join(':');
        if(!origins.has(key))origins.set(key,{...x,source_field:null,fields:new Set()});
        if(x.field)origins.get(key).fields.add(x.source_field || x.field);
      }
      (x.inputs || []).forEach(visit);
    };
    visit(item);
    return [...origins.values()].map(x=>originText({...x,field:[...x.fields].join('、')})).join('；') || originText(item);
  };
  const valueHTML = (item,unit,title,context) => {
    if(!item)return `<div class="fs-source-values"><p>${esc(title)}：待补。</p></div>`;
    const balance=context.kind==='fzb'||item.source==='fzb'||/^(期初|期末)/.test(item.label || '');
    const windowText=/^期初/.test(item.label || '')?'所选期间期初余额':balance?'期末余额':context.mode==='quarter'?'单季度':'本年累计';
    const scope=[item.currency,item.scope].filter(Boolean).join(' · ');
    return `<div class="fs-source-values"><p>${esc(title)} ${esc(item.period || '报告期待补')}：${esc(amount(item,unit))}${title==='本期'?' · '+esc(windowText)+(scope?' · '+esc(scope):''):''}</p></div>`;
  };
  const sourceBodyHTML = (item,old,unit,key,context={}) => {
    const formula=item?.formula || (item?.method==='直接取数'?'直接读取报表项目，不另行加总。':item?.method || '该报告期缺少适用资料');
    const calculation=calculationText(item,unit,key);
    return `<section class="fs-source-item"><h4>${esc(item?.label || '待补指标')}</h4>`+
      `<p><b>指标意义：</b>${esc(meaningText(item,key))}</p>`+
      `<p><b>计算方法／来源：</b>${esc(formula)}</p>`+
      `<div><b>口径说明：</b>${valueHTML(item,unit,'本期',context)}${valueHTML(old,unit,'比较期',context)}`+
      `<p>实际来源：${esc(actualSources(item))}</p>`+
      (item?.inputs?.length?`<p>本期参与计算／核对的具体值：</p><ul>${inputHTML(item,unit)}</ul>`:'')+
      (calculation?`<p>${esc(calculation)}</p>`:'')+
      (item?.baseline_period?`<p>差分基期：${esc(item.baseline_period)} · 字段 ${esc(item.baseline_field || '待补')}</p>`:'')+
      (item?.reason?`<p>缺值／不适用原因：${esc(item.reason)}</p>`:'')+
      (item?.note?`<p>${esc(item.note)}</p>`:'')+
      '<p>金额显示四舍五入，计算使用原始精度；缺失值不代表零。</p></div></section>';
  };
  const sourceHTML = (item,unit='亿元',old,key,context={}) => `<details class="fs-source"><summary>说明</summary>${sourceBodyHTML(item,old,unit,key,context)}</details>`;
  const shareText = (value,total,label) => `占${label}：`+(value!==null && value!==undefined && total>0 ? (value/total*100).toFixed(2)+'%' : '待补');
  const balanceShare = (item,values) => {
    const labels={assets:'总资产',liabilities:'总负债',equity:'股东权益'};
    const label=labels[item.balance_side];
    const total=label?values[item.balance_side]?.value:null;
    return {label:label || '适用合计',pct:item.value!==null && total>0 ? item.value/total*100:null,total};
  };
  // Export only the pure presentation helpers for the local regression tests.
  window.financialStatementFormat = {amount,sourceText,esc,waterfallLabel,waterfallTickFormat,cashChangeText,shareText,balanceShare,sourceHTML,sourceBodyHTML};
  window.initFinancialStatements = state => {
    const el = id => document.getElementById(id);
    const panel = el('statements-panel');
    const historyFilters=prefix=>`
          <label>时间范围<select id="${prefix}-range">
            <option value="3">最近 3 年</option><option value="5">最近 5 年</option>
            <option value="10" selected>最近 10 年</option><option value="0">全部</option>
          </select></label>
          <label>频率<select id="${prefix}-frequency"><option value="quarter">按季度</option><option value="year">按年</option></select></label>
    `;
    panel.innerHTML = `<div class="fs-head"><div><h2>财务分析</h2><p>资产结构、利润来源与现金去向 · <span id="fs-company"></span></p></div><button id="fs-reload" class="refresh" type="button">重新读取本地数据</button></div>
      <div class="fs-controls"><div class="fs-period-control"><label>报告期<select id="fs-period" aria-label="财务分析报告期"></select></label><div class="fs-period-nav" role="group" aria-label="报告期快速切换"><button type="button" id="fs-prev" disabled>上一期</button><button type="button" id="fs-period-step" aria-pressed="false" title="点击切换季度或年度步长">季度</button><button type="button" id="fs-next" disabled>下一期</button></div></div>
      <label id="fs-mode-label">利润与现金流口径<select id="fs-mode"><option value="ytd">本年累计</option><option value="quarter">单季度</option></select></label>
      <label>比较对象<select id="fs-comparison"><option value="year_end">上年末（流量用上年同期）</option><option value="yoy">上年同期</option><option value="previous">上一报告期</option></select></label>
      <label>金额单位<select id="fs-unit"><option>亿元</option><option>万元</option><option>元</option></select></label>
      <label id="fs-display-label">资产负债图<select id="fs-display"><option value="amount">金额</option><option value="share">占本侧合计比例</option></select></label></div>
      <div class="fs-subtabs" role="tablist" aria-label="财务报表">${Object.entries(names).map(([k,n])=>`<button type="button" role="tab" id="fs-tab-${k}" data-statement="${k}" aria-controls="fs-content" aria-selected="${k==='fzb'}" tabindex="${k==='fzb'?0:-1}">${n}</button>`).join('')}</div>
      <p id="fs-status" class="fs-status" role="status" aria-live="polite"></p><div id="fs-content" role="tabpanel" aria-labelledby="fs-tab-fzb">
      <div id="fs-metrics" class="fs-metrics"></div><div class="panel fs-panel"><h3 id="fs-chart-title"></h3><p id="fs-cash-change" hidden></p><p id="fs-chart-note"></p><div class="fs-chart-scroll"><div id="fs-chart" class="fs-chart" role="img"></div></div><div id="fs-cash-buttons" class="fs-cash-buttons" hidden aria-label="现金流明细">${[['cfo','经营活动'],['cfi','投资活动'],['cff','筹资活动']].map(([key,label])=>`<button type="button" data-cash-activity="${key}" aria-controls="fs-cash-detail" aria-expanded="false">${label} · 查看明细</button>`).join('')}</div></div>
      <section id="fs-cash-detail" class="panel fs-panel" hidden aria-labelledby="fs-cash-detail-title"><div class="fs-cash-heading"><div><h3 id="fs-cash-detail-title"></h3><p id="fs-cash-detail-context"></p></div><div class="fs-cash-actions">
        <button type="button" id="fs-cash-toggle" aria-controls="fs-cash-history fs-cash-items">历史趋势</button>
        <button type="button" id="fs-cash-close">收起</button></div></div>
        <div id="fs-cash-history" hidden>
          <div class="fs-controls">${historyFilters('fs-cash')}
            <label>口径<select id="fs-cash-mode"><option value="ytd">本年累计</option><option value="quarter">单季度</option></select></label>
          </div>
          <div id="fs-cash-trend" role="img" aria-label="现金流历史趋势"></div>
        </div>
        <div id="fs-cash-items"><div id="fs-cash-summary" class="fs-cash-summary" aria-live="polite"></div><p id="fs-cash-detail-note"></p><div id="fs-cash-detail-chart" class="fs-chart" role="img"></div><div id="fs-cash-missing"></div><div id="fs-cash-children"></div><p id="fs-cash-warning" class="fs-missing"></p></div></section>
      <div id="fs-expense-panel" class="panel fs-panel" hidden><h3 id="fs-expense-title">期间费用占毛利润</h3><p id="fs-expense-note"></p><div id="fs-expense" class="fs-chart fs-secondary" role="img" aria-label="本期与比较期期间费用占毛利润柱形图"></div></div>
      <div class="panel fs-panel"><h3 id="fs-secondary-title"></h3><p id="fs-secondary-note"></p><div id="fs-secondary" class="fs-chart fs-secondary" role="img"></div></div>
      <div class="panel fs-panel"><h3>关键明细与比较</h3><p id="fs-table-note"></p><div id="fs-table" class="fs-table-scroll"></div></div>
      <details class="panel fs-panel fs-full"><summary>展开完整原始报表</summary><p>保留来源科目名称；单季度金额按同口径累计差分，现金期初取上季末余额。空白科目显示待补，不作为零。</p><div id="fs-full-table" class="fs-table-scroll"></div></details>
      <div class="panel fs-panel"><h3>三表关联观察</h3><p>比较上年同期，展示事实和差异。应收、存货余额变化只是线索，不能替代净利润到经营现金流的精确调节。</p><div id="fs-observations" class="fs-observations"></div></div>
      <div class="panel fs-panel"><h3>分析口径</h3><p id="fs-notes"></p></div></div>`;
    panel.insertAdjacentHTML('beforeend', `
      <dialog id="fs-history" aria-labelledby="fs-history-title">
        <div class="fs-head"><div><h2 id="fs-history-title"></h2><p id="fs-history-context"></p></div>
          <form method="dialog"><button class="refresh" type="submit">关闭 ×</button></form></div>
        <div class="fs-controls">
          ${historyFilters('fs-history')}
          <label>口径<select id="fs-history-mode"><option value="balance">期末余额</option>
            <option value="ytd">本年累计变动</option><option value="quarter">单季度变动</option></select></label>
        </div>
        <p id="fs-history-note"></p><div id="fs-history-chart" role="img"></div>
      </dialog>`);
    const statementFilters=el('statement-filter-details');
    statementFilters.querySelector('.statement-filter-body').append(panel.querySelector('.fs-controls'));
    let data = null, kind = 'fzb', active = false, dirty = true, sequence = 0, controller = null, loading = false;
    let cashActivity = null, cashHistory=false;
    el('fs-cash-toggle').addEventListener('click',()=>{
      cashHistory=!cashHistory;
      if(cashHistory)el('fs-cash-mode').value=data.mode;
      drawCashDetail();
    });
    el('fs-cash-history').querySelectorAll('select').forEach(select=>select.addEventListener('change',drawCashDetail));
    function openCashActivity(key) {
      cashHistory=false;cashActivity=key;drawCashDetail();
      requestAnimationFrame(()=>{
        if(!el('fs-cash-detail').hidden)el('fs-cash-detail').scrollIntoView({block:'start',
          behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
      });
    }
    panel.querySelectorAll('[data-cash-activity]').forEach(button=>button.addEventListener('click',()=>openCashActivity(button.dataset.cashActivity)));
    el('fs-cash-close').addEventListener('click',()=>{
      const button=panel.querySelector(`[data-cash-activity="${cashActivity}"]`);
      cashActivity=null;drawCashDetail();button?.focus();
    });
    let cashResizeTimer;
    window.addEventListener('resize',()=>{
      clearTimeout(cashResizeTimer);
      if(active&&kind==='llb'&&cashActivity)cashResizeTimer=setTimeout(drawCashDetail,100);
    });
    function selectTab(selected) {
      active = selected === 'statements';
      try{sessionStorage.setItem('investment-research-tab-v1',selected);}catch{}
      statementFilters.hidden = !active;
      el('trend-tab').closest('.shell').classList.toggle('statement-filters-active',active);
      for (const key of ['trend','business','statements','notes','industry','maintenance']) {
        const id=key+'-tab';
        const on = key === selected; el(id).setAttribute('aria-selected',String(on)); el(id).tabIndex = on?0:-1;
        el(key+'-panel').hidden = !on;
      }
      if (active) { if (dirty && !loading) load(); else if (data) render(); }
      else window.dispatchEvent(new Event('resize'));
      window.dispatchEvent(new CustomEvent('research-tab-changed',{detail:{tab:selected}}));
    }
    const researchNav=el('trend-tab').closest('[role="tablist"]');
    const compactNav=window.matchMedia('(max-width:800px)');
    const navOrientation=()=>researchNav.setAttribute('aria-orientation',compactNav.matches?'horizontal':'vertical');
    navOrientation();compactNav.addEventListener('change',navOrientation);
    ['trend','business','statements','notes','industry','maintenance'].forEach(key=>el(key+'-tab').addEventListener('click',()=>{
      selectTab(key);el(key+'-panel').scrollIntoView({block:'start',behavior:'instant'});
    }));
    function tabKeys(buttons, activate) {
      buttons.forEach((button,index)=>button.addEventListener('keydown',event=>{
        let next;
        if (event.key==='ArrowRight') next=(index+1)%buttons.length;
        if (event.key==='ArrowLeft') next=(index+buttons.length-1)%buttons.length;
        if(buttons[0].closest('[role="tablist"]')?.getAttribute('aria-orientation')==='vertical'){
          if(event.key==='ArrowDown')next=(index+1)%buttons.length;
          if(event.key==='ArrowUp')next=(index+buttons.length-1)%buttons.length;
        }
        if (event.key==='Home') next=0;
        if (event.key==='End') next=buttons.length-1;
        if (next!==undefined) {event.preventDefault();activate(buttons[next]);buttons[next].focus();}
      }));
    }
    tabKeys(['trend','business','statements','notes','industry','maintenance'].map(key=>el(key+'-tab')),button=>button.click());
    const subtabButtons = [...panel.querySelectorAll('[data-statement]')];
    function selectStatement(selected) {
      kind=selected;
      try{sessionStorage.setItem('investment-statement-tab-v1',kind);}catch{}
      subtabButtons.forEach(button=>{const on=button.dataset.statement===kind;button.setAttribute('aria-selected',String(on));button.tabIndex=on?0:-1;});
      el('fs-content').setAttribute('aria-labelledby','fs-tab-'+kind);
      render();
    }
    subtabButtons.forEach(button=>button.addEventListener('click',()=>selectStatement(button.dataset.statement)));
    tabKeys(subtabButtons,button=>button.click());
    try{
      const saved=sessionStorage.getItem('investment-statement-tab-v1');
      if(Object.hasOwn(names,saved))selectStatement(saved);
    }catch{}
    async function load() {
      const request=++sequence; controller?.abort();controller=new AbortController();loading=true;dirty=false;
      el('fs-status').textContent = '正在读取本地财报…';
      const query=new URLSearchParams({code:state.code,mode:el('fs-mode').value,comparison:el('fs-comparison').value});
      if(el('fs-period').value)query.set('period',el('fs-period').value);
      try {
        const response=await fetch('/api/statements?'+query,{cache:'no-store',signal:controller.signal});
        const fresh=await response.json();
        if(request!==sequence)return;
        if(!response.ok)throw new Error(fresh.error || '读取失败');
        data=fresh;
        el('fs-period').innerHTML=fresh.periods.map(p=>`<option value="${esc(p)}">${esc(p)} · ${{'03-31':'一季报','06-30':'中报','09-30':'三季报','12-31':'年报'}[p.slice(5)]}</option>`).join('');
        el('fs-period').value=fresh.period || '';
        updatePeriodNav();
        render();
      } catch(error) {
        if(request!==sequence || error.name==='AbortError')return;
        dirty=true;
        el('fs-status').textContent='读取失败：'+error.message+(data?'。当前保留 '+data.period+' 的上一份展示，点击重新读取重试。':'。点击重新读取重试。');
      } finally {if(request===sequence){loading=false;if(dirty&&active&&data && el('fs-status').textContent==='正在读取本地财报…')load();}}
    }
    el('fs-period').addEventListener('change',()=>{updatePeriodNav();load();});
    ['fs-mode','fs-comparison'].forEach(id=>el(id).addEventListener('change',load));
    ['fs-unit','fs-display'].forEach(id=>el(id).addEventListener('change',render));
    el('fs-reload').addEventListener('click',load);
    let periodStep='quarter';
    function updatePeriodNav(){
      const options=[...el('fs-period').options].map(option=>option.value),current=el('fs-period').value,index=options.indexOf(current);
      const target=direction=>{
        if(index<0)return -1;
        if(periodStep==='quarter')return index-direction>=0&&index-direction<options.length?index-direction:-1;
        const [year,month,day]=current.split('-').map(Number),targetDate=`${year+direction}-${String(month).padStart(2,'0')}-${String(day).padStart(2,'0')}`;
        const candidates=options.filter(p=>direction<0?p<current&&p<=targetDate:p>current&&p>=targetDate).sort();
        const destination=direction<0?candidates.at(-1):candidates[0];
        return destination?options.indexOf(destination):-1;
      };
      el('fs-prev').disabled=target(-1)<0;el('fs-next').disabled=target(1)<0;
      el('fs-period-step').textContent=periodStep==='quarter'?'季度':'年度';
      el('fs-period-step').setAttribute('aria-pressed',String(periodStep==='year'));
      el('fs-period-step').title=`当前按${periodStep==='quarter'?'季度':'年度'}跳转，点击切换`;
      return target;
    }
    function navigatePeriod(direction){
      const target=updatePeriodNav()(direction);
      if(target<0)return;
      el('fs-period').selectedIndex=target;updatePeriodNav();load();
    }
    el('fs-prev').addEventListener('click',()=>navigatePeriod(-1));el('fs-next').addEventListener('click',()=>navigatePeriod(1));
    el('fs-period-step').addEventListener('click',()=>{periodStep=periodStep==='quarter'?'year':'quarter';updatePeriodNav();});
    window.addEventListener('financial-facts-updated',event=>{if(event.detail.code===state.code){dirty=true;if(active)load();}});
    window.addEventListener('dashboard-data-state',event=>{if(event.detail.code===state.code&&!event.detail.updating){dirty=true;if(active)load();}});
    function plot(id,traces,extra={},lightColors) {
      if(!el(id)._fullLayout)el(id).replaceChildren();
      if(typeof Plotly==='undefined'){el(id).textContent='图表组件未加载，明细表仍可查看。';return;}
      return (globalThis.ResearchTheme?.plot ?? Plotly.react)(id,traces,{paper_bgcolor:'transparent',plot_bgcolor:'transparent',font:{color:'#d8e6e9',family:'Microsoft YaHei UI, Arial'},
        margin:{l:65,r:25,t:30,b:95},showlegend:false,hovermode:'closest',
        xaxis:{tickangle:-25,automargin:true},yaxis:{gridcolor:'#304049',zerolinecolor:'#56717e',title:{text:el('fs-unit').value},automargin:true},...extra},
        {responsive:true,displaylogo:false,locale:'zh-CN'},lightColors);
    }
    function empty(id,message) {if(typeof Plotly!=='undefined')Plotly.purge(id);el(id).innerHTML=`<div class="fs-chart-empty">${esc(message)}</div>`;}
    function drawWaterfall(rows,title) {
      const unavailable=rows.filter(x=>x.value===null);
      if(unavailable.length){empty('fs-chart','瀑布图待补：'+unavailable.map(x=>x.label).join('、')+'。下方明细保留已有数值。');return;}
      const divisor=scales[el('fs-unit').value];
      const cashReference=kind==='llb'?{
        shapes:[{type:'line',xref:'paper',x0:0,x1:1,yref:'y',y0:rows[0].value/divisor,y1:rows[0].value/divisor,
          line:{color:'#f4d35e',width:1.5,dash:'dash'},layer:'below'}],
        annotations:[{xref:'paper',x:1,xanchor:'right',yref:'y',y:rows[0].value/divisor,
          text:'期初余额参考线',showarrow:false,yshift:18,font:{color:'#f4d35e',size:12},bgcolor:'#1a2227'}]
      }:{shapes:[],annotations:[]};
      plot('fs-chart',[{type:'waterfall',x:rows.map(x=>x.label),y:rows.map(x=>x.value/divisor),measure:rows.map(x=>x.measure),
        text:rows.map(x=>amount({...x,unit:'元'},el('fs-unit').value)),textposition:'outside',cliponaxis:false,
        customdata:rows.map(x=>{
          const detail=[x.detail?.formula?'计算口径：'+x.detail.formula:'',x.detail?.note||'',
            x.detail?.source&&x.detail?.field?`来源字段：${x.detail.source}.${x.detail.item_source||''}.${x.detail.field}（${x.detail.method||'直接取数'}）`: '']
            .filter(Boolean).map(esc).join('<br>');
          return esc(amount({value:x.value,unit:'元'},el('fs-unit').value))+'<br>'+esc(shareText(x.value,
          kind==='llb'?data.values.cash_start.value:data.values[data.financial_company?'revenue':'total_revenue'].value,
          kind==='llb'?'期初现金及等价物':data.financial_company?'营业收入':'营业总收入'))+(detail?'<br>'+detail:'');
        }),
        hovertemplate:'%{x}<br>%{customdata}<extra></extra>',
        connector:{line:{color:'#68818b',dash:'dot'}},increasing:{marker:{color:'#64c6b0'}},decreasing:{marker:{color:'#d99183'}},totals:{marker:{color:'#38a9c0'}}}],
        {...cashReference,xaxis:{type:'category',tickmode:'array',tickvals:rows.map(x=>x.label),ticktext:rows.map(x=>waterfallLabel(x.label)),
          tickangle:0,automargin:true,categoryorder:'array',categoryarray:rows.map(x=>x.label)},
        yaxis:{title:{text:el('fs-unit').value},gridcolor:'#304049',zerolinecolor:'#56717e',zerolinewidth:1.5,
          rangemode:'tozero',tickformat:waterfallTickFormat(rows,divisor),exponentformat:'none',automargin:true},margin:{l:75,r:25,t:35,b:75}});
      el('fs-chart').setAttribute('aria-label',title);
      if(el('fs-chart').on){
        el('fs-chart').removeAllListeners('plotly_click');
        el('fs-chart').on('plotly_click',event=>{
          const row=rows[event.points?.[0]?.pointNumber];
          if(kind==='lrb')return openHistory(row);
          if(kind!=='llb')return;
          const key={'经营净现金流':'cfo','投资净现金流':'cfi','筹资净现金流':'cff'}[row?.label];
          if(key)openCashActivity(key);
        });
      }
    }
    function drawCashDetail() {
      const visible=kind==='llb'&&cashActivity&&data?.period;
      el('fs-cash-detail').hidden=!visible;
      panel.querySelectorAll('[data-cash-activity]').forEach(button=>button.setAttribute('aria-expanded',String(Boolean(visible&&button.dataset.cashActivity===cashActivity))));
      if(!visible)return;
      el('fs-cash-items').hidden=cashHistory;
      el('fs-cash-history').hidden=!cashHistory;
      el('fs-cash-toggle').textContent=cashHistory?'返回明细':'历史趋势';
      if(cashHistory)return drawCashHistory();
      const group=data.sections.llb.cashflow_details?.[cashActivity];
      const labels={cfo:'经营活动',cfi:'投资活动',cff:'筹资活动'},unit=el('fs-unit').value;
      el('fs-cash-detail-title').textContent=labels[cashActivity]+'现金流明细';
      el('fs-cash-detail-context').textContent=`${data.period} · ${data.mode==='quarter'?'单季度':'本年累计'} · ${data.sections.llb.scope||'合并范围待确认'} · ${data.sections.llb.currency||'币种待确认'}`;
      el('fs-cash-summary').innerHTML=[['净现金流（总览）',data.values[cashActivity]],['流入合计',group?.inflow],['流出合计',group?.outflow]].map(([label,item])=>`<span>${label} <strong>${esc(amount(item,unit))}</strong></span>`).join('');
      el('fs-cash-detail-note').textContent=`绿色为流入科目，橙色为流出科目；横轴为现金影响（${unit}），流出金额取反，来源负值保留反向影响。金额两位小数，占比一位；占比＝原科目金额÷对应活动披露的流入／流出小计，分母缺失或非正显示待补。`;
      const rows=group?.items||[],valid=rows.filter(row=>row.value!==null),missing=rows.filter(row=>row.value===null);
      const disclosures=(id,title,items)=>{
        el(id).innerHTML=items.length?`<details class="fs-source"><summary>${esc(title)}（${items.length} 项）</summary><ul>${items.map(row=>`<li>${esc(row.label)}：${esc(amount(row,unit))}${row.reason?' · '+esc(row.reason):''}</li>`).join('')}</ul></details>`:'';
      };
      disclosures('fs-cash-missing','待补条目（不绘制为零）',missing);
      disclosures('fs-cash-children','其中子项（已包含在父项中，不重复入图）',group?.children||[]);
      const warnings=[...(group?.warnings||[])];
      if(group?.net?.value!==null&&group?.net?.value!==undefined&&data.values[cashActivity].value!==null&&Math.abs(group.net.value-data.values[cashActivity].value)>1)
        warnings.push('总览净额与本现金流量表披露净额不一致，请展开原始报表核对来源修订。');
      el('fs-cash-warning').textContent=warnings.join(' ');
      if(!valid.length){empty('fs-cash-detail-chart','本期没有可绘制的现金流明细，请查看待补条目及完整原始报表。');return;}
      const width=el('fs-cash-detail-chart').clientWidth||900,left=Math.min(350,Math.max(110,width*.36));
      const wrap=label=>{const count=Math.max(6,Math.floor(left/13)-2);return (label.match(new RegExp('.{1,'+count+'}','gu'))||[label]).map(esc).join('<br>');};
      const rowHeight=Math.max(48,...valid.map(row=>wrap(row.label).split('<br>').length*18+12));
      const divisor=scales[unit],values=valid.map(row=>row.signed_value/divisor);
      const low=Math.min(0,...values),high=Math.max(0,...values),padding=(high-low||1)*.28;
      el('fs-cash-detail-chart').style.height=Math.max(300,valid.length*rowHeight+75)+'px';
      plot('fs-cash-detail-chart',[{type:'bar',orientation:'h',x:values,y:valid.map(row=>row.label),
        marker:{color:valid.map(row=>row.direction==='inflow'?'#64c6b0':'#d99183')},
        text:valid.map(row=>(row.signed_value>0?'+':'')+(row.signed_value/divisor).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})+'（'+(row.share_pct===null?'占比待补':row.share_pct.toFixed(1)+'%')+'）'),
        textposition:'outside',cliponaxis:false,
        customdata:valid.map(row=>[wrap(row.label),esc(amount(row,unit)),row.share_pct===null?'待补':row.share_pct.toFixed(1)+'%']),
        hovertemplate:'%{customdata[0]}<br>原科目金额：%{customdata[1]}<br>现金影响：%{x:,.2f} '+esc(unit)+'<br>占对应小计：%{customdata[2]}<extra></extra>'}],
        {hovermode:'closest',hoverlabel:{bgcolor:'#172026',bordercolor:'#607984',font:{color:'#e9f1f5',size:13,family:'Microsoft YaHei UI, Arial'},align:'left'},
          bargap:.42,margin:{l:left,r:20,t:25,b:50},
          xaxis:{title:{text:'现金影响（'+unit+'）'},range:[low-padding,high+padding],tickangle:0,gridcolor:'#304049',zerolinecolor:'#8da8b3',zerolinewidth:1.5,showspikes:false,automargin:true},
          yaxis:{type:'category',tickmode:'array',tickvals:valid.map(row=>row.label),ticktext:valid.map(row=>wrap(row.label)),
            categoryorder:'array',categoryarray:valid.map(row=>row.label),autorange:'reversed',showspikes:false,automargin:true,title:{text:''}}});
      el('fs-cash-detail-chart').setAttribute('aria-label',labels[cashActivity]+'具体条目横向柱状图，流入为正方向，流出取反，占比基于各自披露小计');
    }
    function table(rows,comparison,denominator) {
      const prior=new Map(comparison.map(x=>[x.item_source+':'+x.field,x]));
      const currentUnit=el('fs-unit').value;
      const groups={
        fzb:[
          ['流动资产',new Set(['TOTCURRASSET','CURFDS','CASHANDDEPOCENB','TRADFINASSET','DERIFINAASSET','NOTESRECE','ACCORECE','NOTESACCORECE','PREP','OTHERRECE','INVE','CONTRACTASSET','ACCHELDFORS','OTHERCURRASSE'])],
          ['非流动资产',new Set(['TOTALNONCASSETS','EQUIINVE','INVEPROP','FIXEDASSETOT','FIXEDASSENET','CONSPROG','CONSPROGTOT','INTAASSET','GOODWILL','LOGPREPEXPE','DEFETAXASSET','OTHERNONCASSE'])],
          ['流动负债',new Set(['TOTALCURRLIAB','SHORTTERMBORR','TRADFINLIAB','NOTESPAYA','ACCOPAYA','NOTESACCOPAYA','CONTRACTLIAB','ADVAPAYM','COPEWORKERSAL','TAXESPAYA','OTHERCURRELIABI','EXPECURRLIAB'])],
          ['非流动负债',new Set(['TOTALNONCLIAB','LONGBORR','BDSPAYA','LEASELIAB','LONGPAYA','DEFEINCOTAXLIAB','OTHERNONCLIABI'])],
          ['所有者权益',new Set(['RIGHAGGR','TOTSHAREQUI','PARESHARRIGH','MINYSHARRIGH','CAPISTOCK','CAPISURP','RESE','UNDIPROF','TREASTK','OCL','OTHEQUIN','GENERISKRESE'])]
        ],
        lrb:[
          ['营业收入',new Set(['BIZINCO','BIZTOTINCO','EARNPREM','INTEINCO','POUNINCO','NETINTEINCO','NETPOUNINCO','NETINVINCO'])],
          ['营业成本与税费',new Set(['BIZCOST','BIZTOTCOST','BIZTAX'])],
          ['期间费用',new Set(['SALESEXPE','MANAEXPE','DEVEEXPE','FINEXPE'])],
          ['其他经营损益',new Set(['OTHERINCO','INVEINCO','VALUECHGLOSS','CREDITIMPLOSSEPROFIT','ASSEIMPALOSSPROFIT','ASSETSDISLINCO','OPERPROFIT','PERPROFIT'])],
          ['利润与所得税',new Set(['NONOREVE','NONOEXPE','TOTPROFIT','INCOTAXEXPE','INCOTAX','NETPROFIT','PARENETP','NETPARECOMPPROF','MINYSHARRIGH'])]
        ],
        llb:[
          ['经营活动现金流',new Set(['BIZCASHINFL','LABORGETCASH','TAXREFD','OTHERBIZGETCASH','RECEOTHERBIZCASH','BIZCASHOUTF','LABOPAYC','PAYWORKCASH','PAYTAX','PAYACTICASH','PAYOTHERBIZCASH','MANANETR','DEPONETR','CUSTDEPO','CUSTLOANNETDECR','LOANSNETR','FININSTDEPO','FININSTNETR','FDSBORRNETR','LENDCASHOUTFNET','DEPOTOCENBANK','DEPOTOOTHERBANKS','WITHFINDEPONET','REDUFINDEPONET','REPAYFINBORRNET','REPAYCENBORRNET'])],
          ['投资活动现金流',new Set(['INVCASHINFL','WITHINVGETCASH','INVERETUGETCASH','DISPFIXASSEGETCASH','DISPEQUIINVGETC','INVCASHOUTF','ACQUASSETCASH','INVPAYC','PAYINVECASH','INVNETCASHFLOW'])],
          ['筹资活动现金流',new Set(['FINCASHINFL','LOANGETCASH','RECEFROMLOAN','CENBANKBORRNETINCR','BANKLOANNETINCR','INVRECECASH','INCREQUIGETCASH','ISSBDRECECASH','FINCASHOUTF','DEBTPAYCASH','DIVIPROFPAYCASH','FINNETCFLOW'])],
          ['其他项目',new Set(['CHGEXCHGCHGS','EXCHCHGCASHEFFE','CASHEQUINETINCR','CASHNETR','CASHEQUIOPENBALA','CASHEQUFINBALA','CASHOPENBALA','CASHFINALBALA'])]
        ]
      }[kind]||[];
      const buckets=groups.map(([label,codes])=>({label,rows:[]}));
      const other={label:'其他科目',rows:[]};
      const inferred=new Map();
      for(const item of rows){
        let bucket=buckets.find((group,index)=>groups[index][1].has(item.field));
        if(!bucket){
          let label='其他科目';
          if(kind==='fzb'){
            const title=item.label;
            if(item.balance_side==='liabilities')label=/非流动|长期|租赁负债|应付债券|递延所得税负债|预计负债/.test(title)?'非流动负债':'流动负债';
            else if(item.balance_side==='equity')label='所有者权益';
            else if(/非流动|长期|固定资产|无形资产|商誉|在建工程|投资性房地产|使用权资产|递延所得税资产|长期待摊|债权投资/.test(title))label='非流动资产';
            else if(/流动|货币资金|现金|应收|存货|预付|结算备付|拆出资金|合同资产|持有待售|一年内到期/.test(title))label='流动资产';
            else label='其他资产';
          }
          else if(kind==='lrb')label=/收入|收益/.test(item.label)?'其他收入与收益':/费用|成本|税金|损失/.test(item.label)?'其他成本与费用':'其他利润项目';
          else if(kind==='llb')label=/投资|处置|购建|股权投资|债券投资|证券投资|收回投资|取得投资收益/.test(item.label)?'投资活动现金流':/筹资|借款|发行|吸收投资|股本|债务|股利|偿还|融资/.test(item.label)?'筹资活动现金流':/经营|商品|劳务|职工|税费|保费|再保险|存款|贷款|拆入|拆出|中央银行|同业|回购|金融机构|利息|手续费|委托|贴现|客户/.test(item.label)?'经营活动现金流':'其他项目';
          if(label==='其他科目')other.rows.push(item);
          else if(buckets.some(group=>group.label===label))buckets.find(group=>group.label===label).rows.push(item);
          else {if(!inferred.has(label))inferred.set(label,{label,rows:[]});inferred.get(label).rows.push(item);}
        } else bucket.rows.push(item);
      }
      const renderRows=(items,shareDenominator=null)=>items.map(x=>{const old=prior.get(x.item_source+':'+x.field),ratio=kind==='fzb'?balanceShare(x,data.values):null;
          const share=x.unit==='元'&&x.value!==null?(kind==='fzb'?(ratio.pct===null?'—':ratio.pct.toFixed(2)+'%'):
            kind==='llb'?shareDenominator?.value!==null&&shareDenominator?.value!==undefined&&shareDenominator.value!==0?(x.value/shareDenominator.value*100).toFixed(2)+'%':'—':
            denominator>0?(x.value/denominator*100).toFixed(2)+'%':'—'):'—';
          const diff=x.value!==null&&old?.value!==null&&old?.value!==undefined&&old.unit===x.unit?amount({...x,value:x.value-old.value},currentUnit):'—';
          return `<tr><td>${esc(x.label)}</td><td class="${x.value===null?'fs-missing':''}" title="${esc(x.reason || '')}">${esc(amount(x,currentUnit))}</td><td>${share}</td><td>${esc(amount(old,currentUnit))}</td><td>${esc(diff)}</td><td>${sourceHTML(x,currentUnit,old,null,{kind,mode:data.mode})}</td></tr>`;}).join('');
      const header='<table class="fs-table"><thead><tr><th>科目</th><th>本期</th><th>占比</th><th>比较期</th><th>变动额</th><th>说明</th></tr></thead><tbody>';
      const renderGroup=group=>{
        if(kind!=='llb')return `<details class="fs-report-group" open><summary>${esc(group.label)}</summary>${header}${renderRows(group.rows)}</tbody></table></details>`;
        const directions=[['流入',new Set(['BIZCASHINFL','INVCASHINFL','FINCASHINFL','LABORGETCASH','TAXREFD','OTHERBIZGETCASH','RECEOTHERBIZCASH','WITHINVGETCASH','INVERETUGETCASH','DISPFIXASSEGETCASH','DISPEQUIINVGETC','DISPSUBSGETCASH','LOANGETCASH','RECEFROMLOAN','CENBANKBORRNETINCR','BANKLOANNETINCR','INVRECECASH','INCREQUIGETCASH','ISSBDRECECASH','DEPONETR','CUSTDEPO','CUSTLOANNETDECR','FDSBORRNETR','FININSTNETR','WITHFINDEPONET'])],
          ['流出',new Set(['BIZCASHOUTF','INVCASHOUTF','FINCASHOUTF','LABOPAYC','PAYWORKCASH','PAYTAX','PAYACTICASH','PAYOTHERBIZCASH','ACQUASSETCASH','INVPAYC','PAYINVECASH','DEBTPAYCASH','DIVIPROFPAYCASH','LOANSNETR','DEPOTOCENBANK','DEPOTOOTHERBANKS','REPAYFINBORRNET','REPAYCENBORRNET','REDUFINDEPONET'])],
          ['净额',new Set(['MANANETR','INVNETCASHFLOW','FINNETCFLOW'])],['其他流量',new Set()]];
        const branches=Object.fromEntries(directions.map(([label])=>[label,[]]));
        for(const item of group.rows){
          let direction=directions.find(([,codes])=>codes.has(item.field))?.[0];
          if(!direction)direction=/净额|净现金流/.test(item.label)?'净额':/流入|收到|收取|收回|取得借款|净增加/.test(item.label)?'流入':/流出|支付|偿还|缴纳|购建|净减少/.test(item.label)?'流出':'其他流量';
          branches[direction].push(item);
        }
        const subtotalFields={'经营活动现金流':{流入:'BIZCASHINFL',流出:'BIZCASHOUTF'},'投资活动现金流':{流入:'INVCASHINFL',流出:'INVCASHOUTF'},'筹资活动现金流':{流入:'FINCASHINFL',流出:'FINCASHOUTF'}}[group.label]||{};
        return `<details class="fs-report-group" open><summary>${esc(group.label)}</summary>`+directions.filter(([label])=>branches[label].length).map(([label])=>{
          const subtotal=subtotalFields[label]?data.sections[kind].full_items.find(item=>item.field===subtotalFields[label]):null;
          return `<details class="fs-report-subgroup" open><summary>${esc(label)}</summary>${header}${renderRows(branches[label],subtotal)}</tbody></table></details>`;
        }).join('')+`</details>`;
      };
      return [...buckets,...inferred.values()].filter(group=>group.rows.length).map(renderGroup).join('')+
        (other.rows.length?`<details class="fs-report-group" open><summary>${esc(other.label)}</summary>${header}${renderRows(other.rows)}</tbody></table></details>`:'');
    }
    const historyDialog=el('fs-history');
    let historyItem=null;
    const historyMode=el('fs-history-mode');
    const balanceOptions=[...historyMode.options];
    let lastBalanceMode=historyMode.value;
    const profitOptions=[new Option('本年累计','ytd'),new Option('单季度','quarter')];
    function openHistory(item) {
      if(!item?.history)return;
      const profit=kind==='lrb';
      historyItem=item;
      historyMode.replaceChildren(...(profit?profitOptions:balanceOptions));
      historyMode.value=profit?data.mode:lastBalanceMode;
      el('fs-history-title').textContent=item.label+' · 历史趋势';
      el('fs-history-context').textContent=[el('fs-company').textContent,'截至 '+data.period,
        data.sections[kind].currency,el('fs-unit').value].filter(Boolean).join(' · ');
      historyDialog.showModal();
      drawHistory();
    }
    function historyWindow(prefix,history) {
      const years=Number(el(prefix+'-range').value);
      const annual=el(prefix+'-frequency').value==='year';
      const cutoff=Number(data.period.slice(0,4))-years;
      const start=annual ? (cutoff-(data.period.endsWith('-12-31')?0:1))+'-12-31' : cutoff+data.period.slice(4);
      const rows=history.filter(row=>
        (!annual || row.period.endsWith('-12-31')) && (!years || row.period>start));
      return {rows,annual,mode:el(prefix+'-mode').value,unit:el('fs-unit').value};
    }
    function historyLayout(rows,annual) {
      return {hovermode:'x unified',margin:{l:65,r:20,t:20,b:55},
         hoverlabel:{bgcolor:'#172026',bordercolor:'#607984',font:{color:'#e9f1f5',size:13}},
         xaxis:{type:'date',tickformat:annual?'%Y':'%Y-%m',hoverformat:'%Y-%m-%d',
           tick0:rows[0].period,dtick:annual?'M12':undefined,automargin:true}};
    }
    function drawCashHistory() {
      const {rows,annual,mode,unit}=historyWindow('fs-cash',data.sections.llb.net_history);
      const id='fs-cash-trend';
      el('fs-cash-detail-title').textContent='现金流 · 历史趋势';
      el('fs-cash-detail-context').textContent=['截至 '+data.period,mode==='ytd'?'本年累计':annual?'各年第四季度':'单季度',
        data.sections.llb.currency,unit,
        data.financial_company?'金融企业不适用自由现金流':'自由现金流 = 经营净现金流 − 资本性支出',
        '总净现金流 = 期末现金及现金等价物 − 期初余额'].filter(Boolean).join(' · ');
      const series=[['cfo','经营净现金流','#48b3d1'],['cfi','投资净现金流','#f4d35e'],['cff','筹资净现金流','#b9a0f5'],
        ['cash_after_capex','自由现金流','#fffbd6','line'],
        ['total','总净现金流','#fa8797','line','legendonly'],
        ['capex','资本性支出','#ff9845','bar','legendonly']
      ].filter(([key])=>key!=='cash_after_capex'||!data.financial_company);
      if(!rows.some(row=>series.some(([key])=>row[mode][key]!=null))){
        empty(id,'该范围内没有可用数据，请调整时间范围或口径。');
        return;
      }
      if(el(id).querySelector('.fs-chart-empty'))el(id).replaceChildren();
      const visibility=new Map((el(id).data||[]).map(trace=>[trace.uid,trace.visible]));
      plot(id,series.map(([key,name,color,type,initial=true])=>({
        uid:key,visible:visibility.get(key)??initial,
        ...(type==='line'?{type:'scatter',mode:'lines+markers',line:{color,width:2.5},connectgaps:false}:{type:'bar'}),
        name,marker:{color},x:rows.map(row=>row.period),
        y:rows.map(row=>row[mode][key]==null?null:row[mode][key]/scales[unit]),
        hovertemplate:name+'：%{y:,.2f} '+unit+'<extra></extra>'
      })),{...historyLayout(rows,annual),barmode:'group',showlegend:true,
        legend:{orientation:'h',x:0.5,xanchor:'center',y:1.02,yanchor:'bottom'}},
        new Map([['#ff9845','#c4500b'],['#fffbd6','#e02948']]));
    }
    function drawHistory() {
      if(!historyDialog.open || !historyItem)return;
      const {rows,annual,mode,unit}=historyWindow('fs-history',historyItem.history);
      if(kind==='fzb')lastBalanceMode=mode;
      const notes=kind==='lrb'?{
        ytd:'年初至报告期末累计，正负号沿用利润瀑布图。',
        quarter:annual?'各年第四季度金额，正负号沿用利润瀑布图。':'当季金额，正负号沿用利润瀑布图。'
      }:{
        balance:'各报告期末的余额，不跨期相加。',
        ytd:'期末余额减上年末余额。',
        quarter:annual?'各年第四季度变动，即年末余额减三季度末余额。':'期末余额减上一季度末余额。'
      };
      el('fs-history-note').textContent=notes[mode]+' 缺少同口径数据的期间留空。';
      const id='fs-history-chart';
      if(!rows.some(row=>row[mode]!=null)){
        empty(id,'该范围内没有可用数据，请调整时间范围或口径。');
        return;
      }
      const name=historyItem.label+' · '+el('fs-history-mode').selectedOptions[0].textContent;
      el(id).setAttribute('aria-label',name+'（'+unit+'）');
      if(el(id).querySelector('.fs-chart-empty'))el(id).replaceChildren();
      plot(id,[{type:'bar',name,x:rows.map(row=>row.period),
        y:rows.map(row=>row[mode]==null?null:row[mode]/scales[unit]),
        marker:{color:balanceColor(historyItem)},
        hovertemplate:esc(name)+'：%{y:,.2f} '+unit+'<extra></extra>'}],
        historyLayout(rows,annual));
    }
    historyDialog.querySelectorAll('select').forEach(select=>select.addEventListener('change',drawHistory));
    function outsideHistory(event) {
      const rect=historyDialog.getBoundingClientRect();
      return event.target===historyDialog && (event.clientX<rect.left || event.clientX>rect.right ||
        event.clientY<rect.top || event.clientY>rect.bottom);
    }
    let backdropPress=false;
    historyDialog.addEventListener('pointerdown',event=>{backdropPress=outsideHistory(event);});
    historyDialog.addEventListener('click',event=>{
      if(backdropPress && outsideHistory(event))historyDialog.close();
      backdropPress=false;
    });
    historyDialog.addEventListener('close',()=>{historyItem=null;backdropPress=false;});
    function balanceColor(item) {
      return item.balance_side==='liabilities'?'#d99183':item.balance_side==='equity'?'#64c6b0':'#48b3d1';
    }
    function balanceChart(section) {
      const valid=section.items.filter(x=>x.value!==null);
      const share=el('fs-display').value==='share';
      if(!valid.length){empty('fs-chart','缺少适用资产负债数据，请先查看明细或刷新财务数据。');return;}
      const plotted=valid.map(x=>share?balanceShare(x,data.values).pct:x.value/scales[el('fs-unit').value]);
      plot('fs-chart',[{type:'bar',x:valid.map(x=>x.label),y:plotted,
        marker:{color:valid.map(balanceColor)},
        text:plotted.map(x=>x===null?'':x.toFixed(2)+(share?'%':'')),textposition:'outside',cliponaxis:false,
        customdata:valid.map(x=>{const ratio=balanceShare(x,data.values);return esc(amount(x,el('fs-unit').value))+'<br>'+esc(shareText(x.value,ratio.total,ratio.label));}),
        hovertemplate:'%{x}<br>%{customdata}<extra></extra>'}],
        {yaxis:{title:{text:share?'占对应合计 %':el('fs-unit').value},gridcolor:'#304049',automargin:true},margin:{l:65,r:25,t:35,b:110}});
      const chart=el('fs-chart');
      if(chart.on){
        chart.removeAllListeners('plotly_click');
        chart.on('plotly_click',event=>{
          const item=valid[event.points?.[0]?.pointNumber];
          if(kind!=='fzb'||!item?.history)return;
          openHistory(item);
        });
      }
      const codes=['TOTCURRASSET','TOTALNONCASSETS','TOTALCURRLIAB','TOTALNONCLIAB','RIGHAGGR'];
      if(data.financial_company){
        const metrics=['assets','liabilities','equity'].map(key=>data.values[key]);
        if(metrics.some(x=>x.value===null)){empty('fs-secondary','结构条待补：资产、负债或权益合计缺少适用值。');return;}
        plot('fs-secondary',metrics.map((x,i)=>({type:'bar',orientation:'h',name:x.label,y:[i===0?'资产合计':'负债与权益'],
          x:[x.value/scales[el('fs-unit').value]],marker:{color:['#48b3d1','#d99183','#64c6b0'][i]},hovertemplate:esc(x.label)+'<br>'+esc(amount(x,el('fs-unit').value))+'<br>'+esc(shareText(x.value,data.values.assets.value,i===0?'总资产':'资金来源合计'))+'<extra></extra>'})),
          {barmode:'stack',showlegend:true,legend:{orientation:'h',y:-.3},xaxis:{title:{text:el('fs-unit').value},gridcolor:'#304049'},yaxis:{},margin:{l:110,r:20,t:25,b:65}});
        return;
      }
      const values=codes.map(code=>section.full_items.find(x=>x.field===code));
      if(values.some(x=>!x||x.value===null)){empty('fs-secondary','结构条待补：流动／非流动资产、流动／非流动负债或权益合计缺少适用值。');return;}
      plot('fs-secondary',values.map((x,i)=>({type:'bar',orientation:'h',name:x.label,
        y:[i<2?'资产构成':'负债与权益'],x:[x.value/scales[el('fs-unit').value]],marker:{color:['#48b3d1','#317e9a','#d99183','#ad7167','#64c6b0'][i]},
        hovertemplate:esc(x.label)+'<br>'+esc(amount(x,el('fs-unit').value))+'<br>'+esc(shareText(x.value,data.values.assets.value,i<2?'总资产':'资金来源合计'))+'<extra></extra>'})),{barmode:'stack',showlegend:true,
          legend:{orientation:'h',y:-.3},xaxis:{title:{text:el('fs-unit').value},gridcolor:'#304049'},yaxis:{},margin:{l:110,r:20,t:25,b:65}});
    }
    function secondaryFlows(section) {
      const fields=kind==='lrb'? (data.financial_company?['NETINTEINCO','NETPOUNINCO','NETINVINCO','MANAEXPE']:['BIZCOST','BIZTAX','SALESEXPE','MANAEXPE','DEVEEXPE','FINEXPE']):['BIZCASHINFL','BIZCASHOUTF','INVCASHINFL','INVCASHOUTF','FINCASHINFL','FINCASHOUTF'];
      const prior=new Map(section.comparison_items.map(x=>[x.field,x]));
      const rows=fields.map(code=>section.full_items.find(x=>x.field===code)).filter(Boolean);
      if(!rows.some(x=>x.value!==null)){empty('fs-secondary','暂无适用明细。');return;}
      const revenue=data.values.revenue.value,oldRevenue=data.baseline_values.revenue.value;
      const useRatio=kind==='lrb'&&!data.financial_company;
      plot('fs-secondary',[[false,'本期','#48b3d1'],[true,section.baseline,'#657b8b']].map(([old,name,color])=>({type:'bar',name,x:rows.map(x=>x.label),
        y:rows.map(x=>{const value=(old?prior.get(x.field):x)?.value,r=old?oldRevenue:revenue;return value===null||value===undefined||(useRatio&&!(r>0))?null:value/(useRatio?r/100:scales[el('fs-unit').value]);}),marker:{color},
        customdata:rows.map(x=>{const item=old?prior.get(x.field):x,values=old?data.baseline_values:data.values;
          return esc(amount(item,el('fs-unit').value))+'<br>'+esc(shareText(item?.value,kind==='llb'?values.cash_start.value:values.revenue.value,kind==='llb'?'期初现金及等价物':'营业收入'));}),
        hovertemplate:'%{x}<br>'+esc(name)+'：%{customdata}<extra></extra>'})),{showlegend:true,barmode:'group',legend:{orientation:'h',y:1.15},
        yaxis:{title:{text:useRatio?'占营业收入 %':el('fs-unit').value},gridcolor:'#304049',automargin:true}});
    }
    function expenseChart(section) {
      const analysis=section.expense_analysis;
      if(!analysis){empty('fs-expense','费用分析资料待补，请重新读取本地数据。');return;}
      const current=analysis.current,previous=analysis.comparison;
      const keys=['sales_expense','management_expense','rd_expense','financial_expense','period_expenses'];
      const ratioMode=current.gross_profit.value>0;
      const ratio=(item,group)=>item.value!==null&&group.gross_profit.value>0?item.value/group.gross_profit.value*100:null;
      el('fs-expense-title').textContent=ratioMode?'期间费用占毛利润':'期间费用金额';
      el('fs-expense-note').textContent=`本期毛利润 ${amount(current.gross_profit,el('fs-unit').value)}；比较期毛利润 ${amount(previous.gross_profit,el('fs-unit').value)}。毛利润＝营业收入－营业成本。`+
        (ratioMode?'各期费用除以各期毛利润；比较期毛利润非正或缺失时不绘制其比例。':'本期毛利润非正或缺失，改为金额展示，不计算其比例。')+
        '合计为销售、管理、研发及财务费用之和；缺项则合计待补。财务费用负值表示净收益，不一定全部来自利息收入。';
      const missing=keys.filter(key=>current[key].value===null).map(key=>current[key].label);
      if(missing.length)el('fs-expense-note').textContent+=' 本期待补：'+missing.join('、')+'。';
      const oldMissing=keys.filter(key=>previous[key].value===null).map(key=>previous[key].label);
      if(oldMissing.length)el('fs-expense-note').textContent+=' 比较期待补：'+oldMissing.join('、')+'。';
      const traces=[[current,'本期 '+data.period,'#48b3d1'],[previous,'比较期 '+section.baseline,'#657b8b']].map(([group,name,color])=>({
        type:'bar',name,x:keys.map(key=>current[key].label),
        y:keys.map(key=>ratioMode?ratio(group[key],group):group[key].value===null?null:group[key].value/scales[el('fs-unit').value]),
        marker:{color},text:keys.map(key=>{const value=ratioMode?ratio(group[key],group):group[key].value;
          return value===null?'待补':ratioMode?value.toFixed(2)+'%':(value/scales[el('fs-unit').value]).toFixed(2);}),
        textposition:'outside',cliponaxis:false,
        customdata:keys.map(key=>{const item=group[key],pct=ratio(item,group),other=ratio((group===current?previous:current)[key],group===current?previous:current);
          const difference=pct!==null&&other!==null?(group===current?pct-other:other-pct):null;
          return esc(amount(item,el('fs-unit').value))+'<br>'+esc(shareText(item.value,group.gross_profit.value,'毛利润'))+
            (difference!==null?'<br>本期较比较期：'+(difference>=0?'+':'')+difference.toFixed(2)+' 个百分点':'')+
            (key==='financial_expense'&&item.value<0?'<br>负值表示净收益':'');}),
        hovertemplate:'%{x}<br>'+esc(name)+'<br>%{customdata}<extra></extra>'}));
      plot('fs-expense',traces,{barmode:'group',showlegend:true,legend:{orientation:'h',y:1.15},
        xaxis:{tickangle:0,tickmode:'array',tickvals:keys.map(key=>current[key].label),ticktext:['销售<br>费用','管理<br>费用','研发<br>费用','财务<br>费用','期间费用<br>合计'],automargin:true},
        shapes:[{type:'line',xref:'paper',yref:'paper',x0:.8,x1:.8,y0:0,y1:1,line:{color:'#304049',width:1,dash:'dot'}}],
        yaxis:{title:{text:ratioMode?'占毛利润 %':el('fs-unit').value},gridcolor:'#304049',zerolinecolor:'#8da8b3',zerolinewidth:1.5,automargin:true},
        margin:{l:75,r:25,t:50,b:65}});
    }
    function render() {
      if(!data)return;
      const index=data.periods.indexOf(data.period);
      el('fs-prev').disabled=index<0||index===data.periods.length-1;el('fs-next').disabled=index<=0;
      el('fs-company').textContent=state.code+' '+(data.name || '')+(data.report_currency?' · 列报币种 '+data.report_currency:'');
      el('fs-display-label').hidden=kind!=='fzb';
      if(!data.period){el('fs-content').hidden=true;el('fs-status').textContent='本地尚未保存三表。点击页面上方“刷新数据”获取当前股票财报。';return;}
      el('fs-content').hidden=false;
      const section=data.sections[kind],unit=el('fs-unit').value;
      el('fs-cash-buttons').hidden=kind!=='llb';
      drawCashDetail();
      el('fs-expense-panel').hidden=kind!=='lrb'||data.financial_company;
      const periodText=kind==='fzb'?'期末余额':data.mode==='quarter'?'单季度': '1—'+Number(data.period.slice(5,7))+' 月累计';
      const baselineText=kind==='fzb'?'期末余额':data.mode==='quarter'?'单季度':'1—'+Number(section.baseline.slice(5,7))+' 月累计';
      el('fs-status').textContent=`${data.period} · ${periodText} · 比较期 ${section.baseline}（${baselineText}） · ${section.scope || '合并范围待确认'} · ${section.currency || '币种待确认'}${data.financial_company?' · 金融企业口径':''}。`+section.warnings.join(' ');
      const metricKeys=kind==='fzb'?['assets','leverage','liabilities','cash']:kind==='lrb'?
        (data.financial_company?['revenue','net_profit','parent_profit','deducted_profit']:['revenue','gross_margin','parent_profit','deducted_profit']):
        (data.financial_company?['cfo','cfi','cff','cash_increase']:['cfo','cash_profit','capex','cash_after_capex']);
      const metricItem = (key,group) => {
        const x=group[key];
        if(key==='equity')return {...x,label:'净资产',note:'合并股东权益合计，包含少数股东权益。',
          inputs:[group.assets,group.liabilities],formula:'直接读取所有者权益合计；用资产总额 − 负债总额核对。'};
        const checks={leverage:['liabilities','assets'],gross_margin:['revenue','cost'],net_margin:['net_profit','revenue']};
        const formulas={leverage:'负债总额 ÷ 资产总额 × 100%',gross_margin:'（营业收入 − 营业成本） ÷ 营业收入 × 100%',net_margin:'合并净利润 ÷ 营业收入 × 100%'};
        return checks[key]&&!x.inputs?{...x,inputs:checks[key].map(k=>group[k]),formula:'读取同口径来源比率，并用以下公式核对：'+formulas[key]}:x;
      };
      const metricHTML = key => {
        const x=metricItem(key,data.values),old=metricItem(key,data.baseline_values);
        const comparisons=data.card_comparisons?.[key]||{};
        const growth=(label,value)=>`<span><i>${label}</i><b class="${value===null||value===undefined?'':value>=0?'fs-growth-up':'fs-growth-down'}">${value===null||value===undefined?'—':`${value>0?'+':''}${value.toFixed(1)}%`}</b></span>`;
        const isRoe=key==='roe';
        const compareTitle=isRoe?'同比按同一报告期披露的加权ROE比较；ROE不差分为单季度环比。':kind==='fzb'?'同比、环比按报告期末余额比较。':'同比按相同期间窗口比较；环比按本期单季度与上季度单季度比较。';
        return `<span class="fs-label">${esc(x.label)}</span><strong>${esc(amount(x,unit).replace(/元$/,''))}</strong><small>比较期：${esc(amount(old,unit).replace(/元$/,''))}${x.reason?'<br>'+esc(x.reason):''}</small><div class="fs-card-growth" title="${esc(compareTitle)}">${growth('同比',comparisons.yoy)}${growth('环比',comparisons.qoq)}</div>`;
      };
      el('fs-metrics').innerHTML=metricKeys.map(key=>{
        const extra=kind==='fzb'?{assets:'equity',leverage:'debt_ratio',liabilities:'debt'}[key]:kind==='lrb'?{gross_margin:'parent_net_margin',parent_profit:'roe'}[key]:null;
        const keys=extra?[key,extra]:[key];
        const details=`<details class="fs-source fs-card-source"><summary>说明</summary>${keys.map(k=>sourceBodyHTML(metricItem(k,data.values),metricItem(k,data.baseline_values),unit,k,{kind,mode:data.mode})).join('')}</details>`;
        return `<div class="fs-metric${extra?' fs-metric-pair':''}"><div class="fs-metric-main">${metricHTML(key)}</div>${extra?`<div class="fs-metric-extra">${metricHTML(extra)}</div>`:''}${details}</div>`;
      }).join('');
      const profitTitle=data.values.deducted_profit?.value!==null&&data.values.deducted_profit?.value!==undefined&&
        data.values.parent_profit?.value!==null&&data.values.parent_profit?.value!==undefined?'从收入到扣非归母净利润':
        data.values.parent_profit?.value!==null&&data.values.parent_profit?.value!==undefined?'从收入到归母净利润':'从收入到合并净利润';
      const titles={fzb:'资产放在哪里，资金从哪里来',lrb:profitTitle,llb:'现金为什么增加或减少'};
      el('fs-chart-title').textContent=titles[kind];
      const cashChange=kind==='llb'?cashChangeText(data.values.cash_start.value,data.values.cash_end.value,unit):'';
      el('fs-cash-change').hidden=!cashChange;
      el('fs-cash-change').textContent=cashChange;
      el('fs-chart-note').textContent=kind==='fzb'?'点击柱形查看科目历史金额。蓝色为资产，橙色为负债，绿色为权益。资产占总资产，负债占总负债，权益占股东权益。分项可能含母子科目，不直接加总；待补项目不绘制为零。':kind==='lrb'?
        '点击柱形查看科目历史金额。少数股东损益取 MINYSHARRIGH，扣非归母净利润取 NPCUT；缺失值不补零。':'期初现金及等价物＋三类活动净现金流＋汇率影响＝期末现金及现金等价物。货币资金与现金及现金等价物分别展示。';
      el('fs-secondary-title').textContent=kind==='fzb'?'资产 = 负债 + 权益':kind==='lrb'?(data.financial_company?'金融业务关键收入与费用':'成本与费用占营业收入比例'):'三类活动的现金流入与流出';
      el('fs-secondary-note').textContent=kind==='fzb'?(data.financial_company?'金融企业按资产、负债与权益总额展示，不套用工业企业流动结构。':'流动与非流动结构；资产和负债＋权益使用同一金额坐标。'):kind==='lrb'?'对照同一期间窗口；财务费用保留原始正负号，不重复加入利息费用子项目。':'同时展示流入与流出小计，避免净额掩盖现金进出规模；负值保留来源符号。';
      if(active){if(kind==='fzb')balanceChart(section);else{drawWaterfall(data.charts[kind],titles[kind]);secondaryFlows(section);if(kind==='lrb'&&!data.financial_company)expenseChart(section);}}
      const denominator=kind==='fzb'?data.values.assets.value:kind==='lrb'?data.values.revenue.value:null;
      el('fs-table-note').textContent=`本期 ${data.period}，比较期 ${section.baseline}；${kind==='fzb'?'占比＝科目金额÷对应合计：资产类÷资产总计，负债类÷负债合计，权益类÷股东权益合计。':kind==='lrb'?'占比＝科目金额÷营业收入×100%；营业总收入因包含其他业务收入可能略高于100%，费用保留正负号。':'流入／流出科目占比＝科目金额÷对应活动的流入／流出小计×100%；净额和其他项目不计算该占比。'}金额单位 ${unit}，每股指标单列单位。`;
      el('fs-table').innerHTML=table(section.items,section.comparison_items,denominator);
      el('fs-full-table').innerHTML=table(section.full_items,section.comparison_items,denominator);
      const obs=new Map(data.observations.map(x=>[x.key,x]));
      const grow=key=>{const x=obs.get(key);return x.growth_pct===null?'同比待补':(x.growth_pct>=0?'+':'')+x.growth_pct.toFixed(2)+'%';};
      el('fs-observations').innerHTML=[['收入与应收',`营业收入 ${grow('revenue')}；应收账款 ${grow('receivables')}`,'应收增长快于收入时，进一步核对回款、账龄与销售条件。'],
        ['收入与存货',`营业收入 ${grow('revenue')}；存货 ${grow('inventory')}`,'存货增长需结合产销、备货与减值准备解释。'],
        ['利润与现金',`合并净利润 ${grow('net_profit')}；经营净现金 ${grow('cfo')}`,data.financial_company?'金融企业经营现金受贷款、存款等影响，应结合业务结构解释。':'结合经营占款与购建支出；利润基期非正时不展示增长百分比。']].map(([title,text,note])=>`<div class="fs-observation"><strong>${title}</strong><p>${esc(text)}</p><p>${esc(note)}</p></div>`).join('');
      el('fs-notes').textContent='金额优先核对同口径关键指标，缺少适用值时回退三表。累计与单季度分别计算；余额科目不做季度差分。缺失字段、空值均不当作零，有息债务优先资产负债表，缺值回退关键指标，仅汇总有效分项，缺项列于来源且不代表零；一年内到期非流动负债可能包含非有息项目。货币资金可能含受限资金，不等于可用现金。自由现金流采用经营净现金流减 Capex，不等于严格 FCFF／FCFE；投资收益等不自动认定为非经常性损益。'+(data.financial_company?'金融企业不套用工业企业毛利率及自由现金流指标，完整科目以原报表为准。':'');
    }
    try{const tabs=['trend','business','statements','notes','industry','maintenance'],requested=new URLSearchParams(window.location?.search||'').get('tab');const selected=tabs.includes(requested)?requested:sessionStorage.getItem('investment-research-tab-v1');if(tabs.includes(selected))selectTab(selected);}catch{}
  };
})();
