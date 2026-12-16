// Everything shown here belongs to the current snapshot. Never parse document,
// upload or model text as HTML. Decimal arithmetic is done by the server.
export default function ({parentElement, data}) {
  const root = parentElement.querySelector('.reader');
  const {rows, parts} = data;
  root.replaceChildren();
  function add(parent, tag, className='', text='') {
    const n = document.createElement(tag);
    if (className) n.className = className;
    n.textContent = text;
    parent.append(n);
    return n;
  }
  function link(parent, href, label) {
    if (!href || !/^https:\/\/(static\.cninfo\.com\.cn|www\.stats\.gov\.cn|www\.spb\.gov\.cn)\//.test(href)) return;
    const a=add(parent,'a','',label);
    a.href=href; a.target='_blank'; a.rel='noopener noreferrer';
  }
  if (parts.length) {
    const body = add(root, 'div', 'prose');
    let line, bold=false;
    const newLine=()=>{ line=add(body,'div','prose-line'); bold=false; };
    newLine();
    for (const part of parts) {
      if (typeof part === 'string') {
        part.split('\n').forEach((raw,i)=>{
          if(i) newLine();
          let text=raw;
          if(!line.childNodes.length){
            if(/^#{1,6}\s/.test(text)){
              line.classList.add('heading');
              text=text.replace(/^#{1,6}\s+/,'');
            }
            text=text.replace(/^[-*] /,'• ');
          }
          text.split('**').forEach((word,n)=>{
            if(n) bold=!bold;
            if(word) {
              if(bold) add(line,'strong','',word);
              else line.append(document.createTextNode(word));
            }
          });
        });
      } else {
        const b=add(line,'button','inline',part.text);
        b.title='对照原值与公式';
        b.onclick=()=>{ render(part.row,part.cell); proof.scrollIntoView({block:'nearest'}); };
      }
    }
  }
  const panel=add(root,'div','panel');
  const head=add(panel,'div','head');
  add(head,'h3','','数字依据与复算');
  const pick=add(head,'select');
  pick.setAttribute('aria-label','选择核对指标');
  const issues=rows.filter(r=>r.alert).length;
  rows.forEach((r,i)=>{
    const same=rows.filter(v=>v.metric===r.metric && v.year===r.year &&
      v.entity===r.entity && v.source_id===r.source_id).length>1;
    const label=[r.metric, r.year, r.entity, r.source_id, ...(same?[r.location]:[])].join(' · ');
    add(pick,'option','',(r.alert?'需核对 · ':'')+label).value=String(i);
  });
  const hint = issues ? issues+' 项有差异，切换指标可查看具体原因。' : '';
  add(panel,'p','caption',hint+'点击数字查看出处和公式。同比只核对各组最新一期与上年同期。');
  const meta=add(panel,'p','line');
  const cells=add(panel,'div','cells');
  const status=add(panel,'p','status');
  const proof=add(panel,'div','proof');
  proof.setAttribute('aria-live','polite');
  function render(i, chosen='') {
    pick.value=String(i);
    const r=rows[i];
    meta.textContent=r.entity+(r.code?'（'+r.code+'）':'')+' · '+r.scope+' · '+
      (r.currency==='不适用'?'':r.currency==='未明示'?'币种未明示 · ':r.currency+' · ')+r.unit;
    const figures=Object.keys(r.values).sort().reverse().map(k=>[k,k+(k.length===4?' 年':''),r.values[k]]);
    if(r.growth||r.result) figures.push(['rate',r.result?'复算同比':'原表同比',r.result||r.growth]);
    cells.replaceChildren();
    figures.forEach(([key,label,value])=>{
      const b=add(cells,'button','cell');
      add(b,'span','label',label);
      add(b,'span','number',value);
      b.setAttribute('aria-pressed',String(chosen===key));
      b.onclick=()=>{
        for (const n of cells.children) n.setAttribute('aria-pressed',String(b===n));
        explain(key);
      };
    });
    status.className='status'+(r.alert?' alert':r.matches?'':' neutral');
    status.textContent=[...r.conflicts,r.note].join('\n');
    proof.hidden=!chosen;
    proof.replaceChildren();
    if (chosen) explain(chosen);
    function explain(key) {
      proof.hidden=false;
      proof.replaceChildren();
      const label=key==='rate'?(r.result?'复算同比 '+r.result:'原表同比 '+r.growth):
        key+' · 原表值 '+r.values[key]+' '+r.unit;
      add(proof,'p','line',r.metric+' · '+label);
      if ([r.year,r.prior,'rate'].includes(key)) {
        for (const line of r.formulas) add(proof,'p','formula',line);
      } else {
        add(proof,'p','caption','直接摘录，未参与本期同比计算。');
      }
      if(r.growth && !r.result && key!=='rate') add(proof,'p','caption','原表同比 '+r.growth+'，未独立复算。');
      add(proof,'p','line','['+r.source_id+'] '+r.title);
      add(proof,'p','origin',(r.published?'发布于 '+r.published+' · ':'')+r.location);
      add(proof,'pre','',r.quote);
      if(r.basis){
        const more=add(proof,'details');
        add(more,'summary','',r.basis_page?'查看口径依据 · PDF 第 '+r.basis_page+' 页':'查看口径依据');
        add(more,'pre','',r.basis);
      }
      const links=add(proof,'div','links');
      link(links,r.url,r.page?'打开原表 · 第 '+r.page+' 页':'打开统计公报');
      if(r.basis_url && r.basis_url!==r.url) link(links,r.basis_url,'对照口径 · 第 '+r.basis_page+' 页');
      for (const source of r.balance_sources || []) {
        const more=add(proof,'details');
        add(more,'summary','',source.label+' · 第 '+source.page+' 页');
        add(more,'pre','',source.quote);
        link(more,source.url,'打开原表');
      }
    }
  }
  pick.onchange=()=>render(Number(pick.value));
  render(0);
}
