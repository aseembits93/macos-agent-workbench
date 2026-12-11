// TRUSTED SETUP / VERIFIER ONLY. Never install this in the rollout image.
ObjC.import('Foundation');
function readJSON(path) {
  return JSON.parse(ObjC.unwrap($.NSString.stringWithContentsOfFileEncodingError(path, $.NSUTF8StringEncoding, null)));
}
function writeJSON(path, value) {
  $(JSON.stringify(value)).writeToFileAtomicallyEncodingError(path, true, $.NSUTF8StringEncoding, null);
}
function app() { return Application('com.apple.Numbers'); }
function nativeDate(s) { const a=s.split('-').map(Number); return new Date(a[0],a[1]-1,a[2],12,0,0); }
function isoDate(d) {
  if (!(d instanceof Date)) return String(d);
  return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
}
function table(doc, name) { return doc.sheets.byName(name).tables[0]; }
function create(source, destination, gold) {
  const n=app();
  const d=n.Document({documentTemplate:n.templates.byName('Blank')}); n.documents.push(d);
  const instructions=d.sheets[0]; instructions.name='Instructions';
  const tabs=['Invoices','Payments','Customer Summary'];
  for(const name of tabs) d.sheets.push(n.Sheet({name:name}));
  const rows={
    'Instructions':[['Northstar receivables close',''],['Reporting date',nativeDate(source.reporting_date)],
      ['Work order','Reconcile by invoice ID. Use formulas.'],
      ['Cutoff','Include payment dates on or before the reporting date.'],
      ['Overdue','Yes when Due < Reporting date and Outstanding > 0; otherwise No.'],
      ['Customer totals','Invoiced, Paid, Outstanding, and Overdue Balance.'],
      ['Preserve','All source records and the reporting date.'],
      ['Deliverable','/Users/agent/Desktop/output/receivables-close.numbers'],
      ['Currency','USD. Original synthetic training data.']],
    'Invoices':[['Invoice ID','Customer','Issued','Due','Amount','Paid','Outstanding','Overdue']].concat(
      source.invoices.map(x=>[x.invoice_id,x.customer,nativeDate(x.issued),nativeDate(x.due),x.amount_cents/100,'','',''])),
    'Payments':[['Payment ID','Invoice ID','Date','Amount']].concat(
      source.payments.map(x=>[x.payment_id,x.invoice_id,nativeDate(x.date),x.amount_cents/100])),
    'Customer Summary':[['Customer','Invoiced','Paid','Outstanding','Overdue Balance']].concat(
      source.customers.map(x=>[x,'','','','']))
  };
  for(const name of ['Instructions'].concat(tabs)) {
    const s=d.sheets.byName(name);
    let t;
    if(s.tables.length) t=s.tables[0];
    else { t=n.Table();s.tables.push(t); }
    const values=rows[name]; t.name=name==='Customer Summary'?'Summary':name;
    t.rowCount=values.length; t.columnCount=values[0].length;
    t.headerRowCount=1; t.headerColumnCount=0;
    t.cellRange.fontName='Helvetica Neue';t.cellRange.fontSize=11;
    t.cellRange.textWrap=true;
    for(let r=0;r<values.length;r++) for(let c=0;c<values[r].length;c++) {
      if(values[r][c]!=='') t.rows[r].cells[c].value=values[r][c];
    }
    t.rows[0].backgroundColor=[6682,12850,14906]; t.rows[0].textColor=[65535,65535,65535];
    t.rows[0].height=38;
    for(let c=0;c<values[0].length;c++) t.columns[c].width=name==='Instructions'?(c===0?180:640):(c===1&&name==='Invoices'?165:118);
    for(let r=1;r<values.length;r++) t.rows[r].height=name==='Instructions'?40:28;
    if(name==='Invoices') for(let c=5;c<8;c++) t.columns[c].backgroundColor=[64000,62000,52000];
    if(name==='Customer Summary') for(let c=1;c<5;c++) t.columns[c].backgroundColor=[64000,62000,52000];
    if(name==='Invoices') for(let c=4;c<7;c++) t.columns[c].format='currency';
    if(name==='Payments') t.columns[3].format='currency';
    if(name==='Customer Summary') for(let c=1;c<5;c++) t.columns[c].format='currency';
    // Column styling also touches its header: restore the readable dark header.
    t.rows[0].backgroundColor=[6682,12850,14906];
    t.rows[0].textColor=[65535,65535,65535];
  }
  if(gold) fillGold(d,source);
  d.activeSheet=d.sheets.byName('Instructions');
  n.save(d,{in:Path(destination)});
  d.close({saving:'no'});
}
function fillGold(d, source) {
  const inv=table(d,'Invoices'), summary=table(d,'Customer Summary');
  for(let row=2;row<=source.invoices.length+1;row++) {
    inv.cells.byName('F'+row).value='=SUMIFS(Payments::D,Payments::B,A'+row+',Payments::C,"<="&Instructions::B2)';
    inv.cells.byName('G'+row).value='=E'+row+'-F'+row;
    inv.cells.byName('H'+row).value='=IF(AND(D'+row+'<Instructions::B2,G'+row+'>0),"Yes","No")';
  }
  for(let row=2;row<=source.customers.length+1;row++) {
    for(const [col,ref] of [['B','E'],['C','F'],['D','G']])
      summary.cells.byName(col+row).value='=SUMIF(Invoices::B,A'+row+',Invoices::'+ref+')';
    summary.cells.byName('E'+row).value='=SUMIFS(Invoices::G,Invoices::B,A'+row+',Invoices::H,"Yes")';
  }
}
function value(cell) { const v=cell.value();return v===undefined?null:v; }
function extract(d) {
  const t=table(d,'Invoices'),p=table(d,'Payments'),c=table(d,'Customer Summary');
  const result={reporting_date:isoDate(value(table(d,'Instructions').cells.byName('B2'))),invoices:[],payments:[],customers:[]};
  for(let r=1;r<t.rowCount();r++) {
    const cs=t.rows[r].cells;
    if(!value(cs[0])) continue;
    result.invoices.push({invoice_id:value(cs[0]),customer:value(cs[1]),issued:isoDate(value(cs[2])),due:isoDate(value(cs[3])),
      amount_cents:Math.round(value(cs[4])*100),paid:value(cs[5]),outstanding:value(cs[6]),overdue:value(cs[7]),
      formulas:{paid:cs[5].formula()||null,outstanding:cs[6].formula()||null,overdue:cs[7].formula()||null}});
  }
  for(let r=1;r<p.rowCount();r++) {
    const cs=p.rows[r].cells;if(!value(cs[0]))continue;
    result.payments.push({payment_id:value(cs[0]),invoice_id:value(cs[1]),date:isoDate(value(cs[2])),amount_cents:Math.round(value(cs[3])*100)});
  }
  for(let r=1;r<c.rowCount();r++) {
    const cs=c.rows[r].cells;if(!value(cs[0]))continue;
    const obj={customer:value(cs[0]),formulas:{}};
    ['invoiced','paid','outstanding','overdue_balance'].forEach((k,i)=>{obj[k]=value(cs[i+1]);obj.formulas[k]=cs[i+1].formula()||null;});
    result.customers.push(obj);
  }
  return result;
}
function verify(path,source,probeSources,destination) {
  const n=app();n.activate();delay(2);const d=n.open(Path(path));delay(1);
  const out={baseline:extract(d),probes:{}};
  d.close({saving:'no'});
  // Caller supplies separate filesystem copies, so no mutation of baseline or submission.
  for(const probe of probeSources) {
    const doc=n.open(Path(probe.path));
    table(doc,'Instructions').cells.byName('B2').value=nativeDate(probe.source.reporting_date);
    const p=table(doc,'Payments');
    for(let r=1;r<p.rowCount();r++) {
      const row=p.rows[r].cells;const record=probe.source.payments.find(x=>x.payment_id===row[0].value());
      if(record) {row[2].value=nativeDate(record.date);row[3].value=record.amount_cents/100;}
    }
    delay(1); out.probes[probe.name]=extract(doc); doc.close({saving:'no'});
  }
  writeJSON(destination,out);
}
function run(argv) {
  const config=readJSON(argv[1]);
  if(argv[0]==='create') create(config.source,config.destination,!!config.gold);
  else if(argv[0]==='verify') verify(config.path,config.source,config.probes,config.destination);
  else throw Error('Unknown mode');
  return 'OK';
}
