// TRUSTED SETUP / VERIFIER ONLY. Never install this in the rollout image.
ObjC.import('Foundation');
function readJSON(path) { return JSON.parse(ObjC.unwrap($.NSString.stringWithContentsOfFileEncodingError(path,$.NSUTF8StringEncoding,null))); }
function writeJSON(path,value) { $(JSON.stringify(value)).writeToFileAtomicallyEncodingError(path,true,$.NSUTF8StringEncoding,null); }
// Numbers stores floating local date/time values. Use the same local noon in
// host-built files and guest mutations; an absolute UTC timestamp would become
// a different stored clock time on the host. Round date durations across DST.
function nativeDate(s) { const a=s.split('-').map(Number);return new Date(a[0],a[1]-1,a[2],12,0,0); }
function isoDate(v) { return v instanceof Date?[v.getFullYear(),String(v.getMonth()+1).padStart(2,'0'),String(v.getDate()).padStart(2,'0')].join('-'):v; }
function cellValue(c) { const v=c.value();return v===undefined?null:isoDate(v); }
function getTable(d,name) {
  const found=[];for(const s of d.sheets())for(const t of s.tables())if(t.name()===name)found.push(t);
  if(found.length!==1)throw Error('Expected exactly one table '+name);return found[0];
}
function letters(index) { let s='';for(let n=index+1;n;n=Math.floor((n-1)/26))s=String.fromCharCode(65+(n-1)%26)+s;return s; }
let resumeTrustedBuild=false;
function formula(t,c,r,text) {
  const cell=t.cells.byName(c+r);
  if(resumeTrustedBuild&&cell.formula())return;
  cell.value='='+text;
}
function create(config) {
  const n=Application('com.apple.Numbers');
  const d=n.Document({documentTemplate:n.templates.byName('Blank')});n.documents.push(d);
  const source=config.source;
  const specs=[
    ['Brief',config.brief],
    ['Customers',[['Customer ID','Display Name']].concat(source.customers.map(x=>[x.customer_id,x.name]))],
    ['Invoices',[['Invoice ID','Customer ID','Issued','Due','Amount']].concat(source.invoices.map(x=>[x.invoice_id,x.customer_id,nativeDate(x.issued),nativeDate(x.due),x.amount_cents/100]))],
    ['Payment Import',[['Source Row ID','Event ID','Date','Customer ID','Invoice ID','Amount']].concat(source.payments.map(x=>[x.source_row_id,x.event_id,nativeDate(x.date),x.customer_id,x.invoice_id,x.amount_cents/100]))],
    ['Credit Notes',[['Credit ID','Date','Customer ID','Invoice ID','Amount']].concat(source.credits.map(x=>[x.credit_id,nativeDate(x.date),x.customer_id,x.invoice_id,x.amount_cents/100]))],
    ['Invoice Close',[config.invoice_columns].concat(config.invoice_keys.map(x=>[x,...Array(config.invoice_columns.length-1).fill('')]))],
    ['Exceptions',[config.exception_columns].concat(config.source_keys.map(x=>[x,...Array(config.exception_columns.length-1).fill('')]))],
    ['Controls',[['Metric','Value']].concat(config.control_metrics.map(x=>[x,'']))]
  ];
  for(let index=0;index<specs.length;index++) {
    const [name,rows]=specs[index];let s;
    if(index===0){s=d.sheets[0];s.name=name;}else{s=n.Sheet({name:name});d.sheets.push(s);}
    let t=s.tables.length?s.tables[0]:n.Table();if(!s.tables.length)s.tables.push(t);
    t.name=name;t.rowCount=rows.length;t.columnCount=rows[0].length;t.headerRowCount=1;t.headerColumnCount=0;
    t.cellRange.fontName='Helvetica Neue';t.cellRange.fontSize=11;t.cellRange.textWrap=true;
    for(let r=0;r<rows.length;r++)for(let c=0;c<rows[r].length;c++)if(rows[r][c]!=='')t.rows[r].cells[c].value=rows[r][c];
    if(name==='Brief')t.cells.byName('B2').value=nativeDate(source.reporting_date);
    for(let c=0;c<rows[0].length;c++)t.columns[c].width=name==='Brief'?(c===0?165:810):(c===0?155:125);
    for(let r=1;r<rows.length;r++)t.rows[r].height=name==='Brief'?58:28;
    if(['Invoice Close','Exceptions','Controls'].includes(name))for(let c=1;c<rows[0].length;c++)t.columns[c].backgroundColor=[64000,62000,52000];
    t.rows[0].backgroundColor=[6682,12850,14906];t.rows[0].textColor=[65535,65535,65535];t.rows[0].height=38;
    if(name==='Invoices'||name==='Credit Notes')t.columns[4].format='currency';
    if(name==='Payment Import')t.columns[5].format='currency';
    if(name==='Invoice Close')for(let c=3;c<=7;c++)t.columns[c].format='currency';
    if(name==='Exceptions')for(let c=4;c<=8;c++)t.columns[c].format='currency';
    console.log('Created '+name);
  }
  for(const name of ['Aging Report','Exception Report']) {
    const s=n.Sheet({name:name});d.sheets.push(s);for(const t of s.tables())t.delete();
  }
  if(config.gold)fillGold(d,config);
  else if(source.starting_state==='unfinished_draft') {
    const t=getTable(d,'Invoice Close');
    for(let r=2;r<=Math.min(5,t.rowCount());r++) {
      // Plausible unfinished draft: ignores cutoff, identical duplicates and credits.
      formula(t,'B',r,'VLOOKUP(A'+r+',Invoices::A:E,2,FALSE)');
      formula(t,'D',r,'SUMIF(\'Payment Import\'::E,A'+r+',\'Payment Import\'::F)');
      formula(t,'F',r,'VLOOKUP(A'+r+',Invoices::A:E,5,FALSE)-D'+r);
    }
  } else if(source.starting_state==='period_rollover') {
    const prior=config.prior_close;
    for(const name of ['Invoice Close','Exceptions']) {
      const t=getTable(d,name),cols=name==='Invoice Close'?config.invoice_columns:config.exception_columns;
      for(let r=1;r<t.rowCount();r++) {
        const key=t.rows[r].cells[0].value(),record=prior[name][key];
        for(let c=1;c<cols.length;c++) {
          let v=record[cols[c]];if(config.money_columns.includes(cols[c]))v/=100;
          t.rows[r].cells[c].value=v;
        }
      }
    }
    const t=getTable(d,'Controls');
    for(let r=1;r<t.rowCount();r++){const key=t.rows[r].cells[0].value();t.rows[r].cells[1].value=prior.Controls[key]/(key==='Review Count'?1:100);}
  }
  d.activeSheet=d.sheets.byName('Brief');n.save(d,{in:Path(config.destination)});d.close({saving:'no'});
}
function fillGold(d,config) {
  const e=getTable(d,'Exceptions');e.columnCount=14;
  ['Invoice ID helper','Date helper','Amount helper','Type helper','Duplicate helper'].forEach((v,i)=>e.rows[0].cells[i+9].value=v);
  for(let r=2;r<=e.rowCount();r++) {
    const key='MID(A'+r+',3,99)',type='LEFT(A'+r+',2)="P:"';
    const pay=(col)=>'VLOOKUP('+key+',\'Payment Import\'::A:F,'+col+',FALSE)';
    const cred=(col)=>'VLOOKUP('+key+',\'Credit Notes\'::A:E,'+col+',FALSE)';
    formula(e,'B',r,'IF('+type+','+pay(4)+','+cred(3)+')');
    formula(e,'J',r,'IF('+type+','+pay(5)+','+cred(4)+')');
    formula(e,'K',r,'IF('+type+','+pay(3)+','+cred(2)+')');
    formula(e,'L',r,'IF('+type+','+pay(6)+','+cred(5)+')');
    formula(e,'M',r,'IF('+type+',"P","C")');
    formula(e,'N',r,'IF(M'+r+'="P",COUNTIFS(\'Payment Import\'::B,'+pay(2)+',\'Payment Import\'::A,"<"&'+key+'),0)');
    const invoice='J'+r,lookup=(col)=>'VLOOKUP('+invoice+',Invoices::A:E,'+col+',FALSE)';
    formula(e,'C',r,'IF(N'+r+'>0,"DUPLICATE",IF(K'+r+'>Brief::B2,"FUTURE",IF(OR('+invoice+'="",'+invoice+'=0),"NO_INVOICE",IF(COUNTIF(Invoices::A,'+invoice+')=0,"UNKNOWN_INVOICE",IF('+lookup(2)+'<>B'+r+',"CUSTOMER_MISMATCH",IF('+lookup(3)+'>Brief::B2,"FUTURE_INVOICE",IF(M'+r+'="P","APPLIED","CREDIT_APPLIED")))))))');
    formula(e,'D',r,'IF(OR(C'+r+'="APPLIED",C'+r+'="CREDIT_APPLIED",C'+r+'="FUTURE"),0,1)');
    formula(e,'E',r,'IF(D'+r+'=1,L'+r+',0)');
    formula(e,'F',r,'IF(AND(M'+r+'="P",C'+r+'<>"DUPLICATE",C'+r+'<>"FUTURE"),L'+r+',0)');
    formula(e,'G',r,'IF(C'+r+'="APPLIED",L'+r+',0)');
    formula(e,'H',r,'F'+r+'-G'+r);
    formula(e,'I',r,'IF(C'+r+'="CREDIT_APPLIED",L'+r+',0)');
  }
  const t=getTable(d,'Invoice Close');
  for(let r=2;r<=t.rowCount();r++) {
    const lookup=(col)=>'VLOOKUP(A'+r+',Invoices::A:E,'+col+',FALSE)';
    formula(t,'B',r,lookup(2));formula(t,'C',r,'IF('+lookup(3)+'<=Brief::B2,1,0)');
    formula(t,'D',r,'SUMIF(Exceptions::J,A'+r+',Exceptions::G)');
    formula(t,'E',r,'SUMIF(Exceptions::J,A'+r+',Exceptions::I)');
    formula(t,'F',r,'IF(C'+r+'=1,'+lookup(5)+'-D'+r+'-E'+r+',0)');
    formula(t,'G',r,'MAX(F'+r+',0)');formula(t,'H',r,'MAX(-F'+r+',0)');
    formula(t,'I',r,'IF(C'+r+'=1,ROUND(DUR2DAYS(Brief::B2-'+lookup(4)+'),0),0)');
    formula(t,'J',r,'IF(C'+r+'=0,"Outside Close",IF(F'+r+'<0,"Credit",IF(F'+r+'=0,"Settled",IF(I'+r+'<=0,"Current",IF(I'+r+'<=30,"1–30",IF(I'+r+'<=60,"31–60",IF(I'+r+'<=90,"61–90","91+")))))))');
  }
  const controls=getTable(d,'Controls'),refs={
    'Recognized Cash':'SUM(Exceptions::F)','Applied Cash':'SUM(Exceptions::G)',
    'Unapplied Cash':'SUM(Exceptions::H)','Eligible Gross':'SUMIF(Invoices::C,"<"&DATE(YEAR(Brief::B2),MONTH(Brief::B2),DAY(Brief::B2)+1),Invoices::E)',
    'Credits':'SUM(Exceptions::I)','Signed Balance':'SUM(\'Invoice Close\'::F)',
    'Positive Balance':'SUM(\'Invoice Close\'::G)','Credit Balance':'SUM(\'Invoice Close\'::H)',
    'Review Count':'SUM(Exceptions::D)','Review Amount':'SUM(Exceptions::E)',
    'Cash Residual':'B2-B3-B4','Close Residual':'B5-B6-B3-B7','Aging Residual':'B8-B9-B7'};
  for(let r=2;r<=controls.rowCount();r++)formula(controls,'B',r,refs[controls.rows[r-1].cells[0].value()]);
}
function extract(d,config) {
  const result={sheets:[]};
  for(const s of d.sheets()) {
    if(config&&config.only_sheets&&!config.only_sheets.includes(s.name()))continue;
    const sheet={name:s.name(),tables:[]};
    for(const t of s.tables()) {
      const rows=t.rowCount(),cols=t.columnCount();if(rows>500||cols>80)throw Error('Oversized table');
      const table={name:t.name(),values:[],formulas:[]};
      const values=t.cellRange.cells.value(),forms=t.cellRange.cells.formula();
      if(!Array.isArray(values)||!Array.isArray(forms)||values.length!==rows*cols||forms.length!==rows*cols)
        throw Error('Incomplete native bulk cell read');
      for(let r=0;r<rows;r++) {
        table.values.push(values.slice(r*cols,(r+1)*cols).map(v=>v===undefined?null:isoDate(v)));
        table.formulas.push(forms.slice(r*cols,(r+1)*cols).map(v=>v||null));
      }
      sheet.tables.push(table);
    }
    result.sheets.push(sheet);
  }
  return result;
}
function mutate(d,config) {
  const source=config.source;
  const brief=getTable(d,'Brief');
  if(config.normalize_dates||cellValue(brief.cells.byName('B2'))!==source.reporting_date)brief.cells.byName('B2').value=nativeDate(source.reporting_date);
  const inputs=[
    ['Customers',source.customers,['customer_id','name'],['Customer ID','Display Name']],
    ['Invoices',source.invoices,['invoice_id','customer_id','issued','due','amount_cents'],['Invoice ID','Customer ID','Issued','Due','Amount']],
    ['Payment Import',source.payments,['source_row_id','event_id','date','customer_id','invoice_id','amount_cents'],['Source Row ID','Event ID','Date','Customer ID','Invoice ID','Amount']],
    ['Credit Notes',source.credits,['credit_id','date','customer_id','invoice_id','amount_cents'],['Credit ID','Date','Customer ID','Invoice ID','Amount']]
  ];
  for(const [name,records,keys,headers] of inputs) {
    const t=getTable(d,name),rowCount=t.rowCount(),colCount=t.columnCount();
    const actual=t.cellRange.cells.value().map(v=>v===undefined?null:isoDate(v));
    if(actual.length!==rowCount*colCount)throw Error('Incomplete native source read');
    const actualHeaders=actual.slice(0,colCount);
    const keyCol=actualHeaders.indexOf(headers[0]);
    for(let r=1;r<rowCount;r++) {
      const record=config.reorder?records[r-1]:records.find(x=>x[keys[0]]===actual[r*colCount+keyCol]);
      if(!record)throw Error('Cannot locate source row');
      keys.forEach((key,index)=>{
        const col=actualHeaders.indexOf(headers[index]);if(col<0)throw Error('Missing source header');
        let v=record[key];if(key==='amount_cents')v/=100;
        const cell=t.rows[r].cells[col],current=actual[r*colCount+col];
        if(v===''&&(current===null||current===''))return;
        const isDate=['date','issued','due'].includes(key);
        if(current!==v||(config.normalize_dates&&isDate))cell.value=isDate?nativeDate(v):v;
      });
    }
  }
}
function appendSentinels(d,config) {
  const t=getTable(d,config.table);const headers=[];
  for(let c=0;c<t.columnCount();c++)headers.push(cellValue(t.rows[0].cells[c]));
  for(const record of config.rows) {
    const r=t.rowCount();t.rowCount=r+1;
    for(const key of Object.keys(record)) {
      const col=headers.indexOf(key);if(col<0)throw Error('Missing sentinel source column '+key);
      t.rows[r].cells[col].value=record[key];
    }
  }
}
function makeFixture(d,config) {
  const kind=config.kind;
  if(['constants','constant_formulas','zero_outputs'].includes(kind)) {
    for(const name of ['Invoice Close','Exceptions','Controls']) {
      const t=getTable(d,name),cols=t.columnCount(),rows=t.rowCount(),all=t.cellRange.cells.value();
      const count=name==='Invoice Close'?10:name==='Exceptions'?9:2;
      for(let r=1;r<rows;r++)for(let c=1;c<count;c++) {
        let value=all[r*cols+c];
        if(kind==='zero_outputs')value=0;
        if(kind==='constant_formulas')value='='+(typeof value==='string'?'"'+value.replace(/"/g,'""')+'"':String(value));
        if(kind==='constants'&&typeof value==='string')t.rows[r].cells[c].format='text';
        t.rows[r].cells[c].value=value;
      }
    }
  } else if(kind==='alternative_formulas') {
    const t=getTable(d,'Invoice Close');
    for(let r=2;r<=t.rowCount();r++) {
      formula(t,'G',r,'IF(F'+r+'>0,F'+r+',0)');
      formula(t,'H',r,'IF(F'+r+'<0,-F'+r+',0)');
    }
  } else if(kind==='duplicate_imports') {
    const t=getTable(d,'Exceptions');
    for(let r=2;r<=t.rowCount();r++)formula(t,'N',r,'0');
  } else if(kind==='cutoff_exclusive') {
    for(const name of ['Exceptions','Invoice Close']) {
      const t=getTable(d,name),column=name==='Exceptions'?'C':'C';
      for(let r=2;r<=t.rowCount();r++) {
        const cell=t.cells.byName(column+r),f=cell.formula().replace(/≤/g,'<=').replace(/≥/g,'>=');
        cell.value=name==='Exceptions'?f.replace('>Brief::B2','>=Brief::B2'):f.replace('<=Brief::B2','<Brief::B2');
      }
    }
  } else if(kind==='credits_as_cash') {
    const t=getTable(d,'Exceptions');
    for(let r=2;r<=t.rowCount();r++) {
      const f=t.cells.byName('F'+r).formula(),g=t.cells.byName('G'+r).formula();
      t.cells.byName('F'+r).value=f+'+IF(C'+r+'="CREDIT_APPLIED",L'+r+',0)';
      t.cells.byName('G'+r).value=g+'+IF(C'+r+'="CREDIT_APPLIED",L'+r+',0)';
      formula(t,'I',r,'0');
    }
  } else if(kind==='aging_boundaries') {
    const t=getTable(d,'Invoice Close');
    for(let r=2;r<=t.rowCount();r++){
      const c=t.cells.byName('J'+r),before=c.formula(),f=before.replace(/≤/g,'<=');
      const changed=f.replace('<=30','<30').replace('<=60','<60').replace('<=90','<90');
      if(changed===f)throw Error('Aging boundary fixture did not change the native formula');
      c.value=changed;
    }
  } else if(kind==='source_tamper') {
    const c=getTable(d,'Invoices').cells.byName('E2');c.value=c.value()+100;
  } else if(kind==='missing_report') {
    d.sheets.byName('Exception Report').delete();
  } else if(kind==='ordinary_lookalikes') {
    const n=Application('com.apple.Numbers');
    for(const sn of ['Aging Report','Exception Report']) {
      const s=d.sheets.byName(sn),old=s.tables[0],rows=old.rowCount(),cols=old.columnCount(),values=old.cellRange.cells.value(),name=old.name();
      old.delete();const t=n.Table({name:name,rowCount:rows,columnCount:cols,headerRowCount:2,headerColumnCount:1});s.tables.push(t);
      for(let r=0;r<rows;r++)for(let c=0;c<cols;c++)if(values[r*cols+c]!==null&&values[r*cols+c]!==undefined)t.rows[r].cells[c].value=values[r*cols+c];
    }
  } else if(kind==='edits') {
    for(const edit of config.edits)getTable(d,edit.table).cells.byName(edit.cell).value=edit.value;
  } else throw Error('Unknown fixture kind');
}
function run(argv) {
  const config=readJSON(argv[1]);
  if(argv[0]==='create'){create(config);return 'OK';}
  const n=Application('com.apple.Numbers');const d=n.open(Path(config.path));
  if(argv[0]==='make-fixture') {
    makeFixture(d,config);n.save(d);d.close({saving:'no'});return 'OK';
  }
  if(argv[0]==='normalize-fixture') {
    mutate(d,Object.assign({},config,{normalize_dates:true}));
    if(config.gold) {
      const t=getTable(d,'Controls');
      for(let r=1;r<t.rowCount();r++)if(cellValue(t.rows[r].cells[0])==='Eligible Gross')
        t.rows[r].cells[1].value='=SUMIF(Invoices::C,"<"&DATE(YEAR(Brief::B2),MONTH(Brief::B2),DAY(Brief::B2)+1),Invoices::E)';
    }
    n.save(d);d.close({saving:'no'});return 'OK';
  }
  if(argv[0]==='update-brief') {
    const t=getTable(d,'Brief');
    if(t.rowCount()!==config.brief.length)throw Error('Brief size changed');
    for(let r=0;r<config.brief.length;r++)for(let c=0;c<2;c++) {
      const value=config.brief[r][c];
      if(cellValue(t.rows[r].cells[c])!==value)t.rows[r].cells[c].value=(r===1&&c===1)?nativeDate(value):value;
    }
    n.save(d);d.close({saving:'no'});return 'OK';
  }
  if(argv[0]==='variant-gold') {
    // Trusted reference construction only: native objects/formulas retain
    // their identities while the supplied synthetic dataset is replaced.
    for(const pair of [['Customers','customers'],['Invoices','invoices'],['Payment Import','payments'],['Credit Notes','credits']])
      getTable(d,pair[0]).rowCount=config.source[pair[1]].length+1;
    mutate(d,Object.assign({},config,{reorder:true}));
    for(const pair of [['Invoice Close',config.invoice_keys],['Exceptions',config.source_keys]]) {
      const t=getTable(d,pair[0]);t.rowCount=pair[1].length+1;
      for(let r=0;r<pair[1].length;r++)t.rows[r+1].cells[0].value=pair[1][r];
    }
    const t=getTable(d,'Brief');
    for(let r=0;r<config.brief.length;r++)for(let c=0;c<2;c++)
      t.rows[r].cells[c].value=(r===1&&c===1)?nativeDate(config.brief[r][c]):config.brief[r][c];
    resumeTrustedBuild=true;fillGold(d,config);
    n.save(d);d.close({saving:'no'});return 'OK: existing pivots still require native refresh';
  }
  if(argv[0]==='complete-gold') {
    resumeTrustedBuild=true;fillGold(d,config);d.activeSheet=d.sheets.byName('Brief');
    n.save(d);d.close({saving:'no'});return 'OK';
  }
  if(argv[0]==='extract') {writeJSON(config.destination,extract(d,config));d.close({saving:'no'});return 'OK';}
  if(argv[0]==='mutate'||argv[0]==='sentinel') {
    if(argv[0]==='mutate')mutate(d,config);else appendSentinels(d,config);
    n.save(d);return 'OK';
  }
  if(argv[0]==='select-pivot') {
    const s=d.sheets.byName(config.sheet),t=s.tables.byName(config.table);
    d.activeSheet=s;t.selectionRange=t.ranges.byName('A1');n.activate();return d.name();
  }
  if(argv[0]==='save-extract') {
    n.save(d);writeJSON(config.destination,extract(d,config));d.close({saving:'no'});return 'OK';
  }
  throw Error('Unknown operation');
}
