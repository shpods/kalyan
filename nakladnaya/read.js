/* Чтение накладной прямо в браузере: линии таблицы, ячейки, распознавание, сверка со словарём вкусов */
const Nak=(()=>{
const mk=(w,h)=>{const c=document.createElement('canvas');c.width=Math.max(1,Math.round(w));c.height=Math.max(1,Math.round(h));return c};
const runs=(n,f)=>{const o=[];let a=-1;for(let i=0;i<=n;i++){const on=i<n&&f(i);if(on&&a<0)a=i;if(!on&&a>=0){o.push([a,i-1]);a=-1}}return o};
/* чёрно-белая маска с поправкой на неровный свет */
function mask(cv){
  const W=cv.width,H=cv.height,d=cv.getContext('2d',{willReadFrequently:true}).getImageData(0,0,W,H).data,G=new Float32Array(W*H),I=new Float64Array((W+1)*(H+1));
  for(let y=0;y<H;y++){let s=0;for(let x=0;x<W;x++){const i=y*W+x,g=d[i*4]*.3+d[i*4+1]*.59+d[i*4+2]*.11;G[i]=g;s+=g;I[(y+1)*(W+1)+x+1]=I[y*(W+1)+x+1]+s}}
  const D=new Uint8Array(W*H),r=Math.max(12,Math.round(W/40));
  for(let y=0;y<H;y++)for(let x=0;x<W;x++){const a=Math.max(0,x-r),b=Math.min(W,x+r+1),c=Math.max(0,y-r),e=Math.min(H,y+r+1),m=(I[e*(W+1)+b]-I[c*(W+1)+b]-I[e*(W+1)+a]+I[c*(W+1)+a])/((b-a)*(e-c));D[y*W+x]=G[y*W+x]<m*.72?1:0}
  return{W,H,D}}
function rotate(cv,deg){const a=deg*Math.PI/180,c=mk(cv.width,cv.height),x=c.getContext('2d');x.fillStyle='#fff';x.fillRect(0,0,c.width,c.height);x.translate(c.width/2,c.height/2);x.rotate(a);x.drawImage(cv,-cv.width/2,-cv.height/2);return c}
/* угол наклона: при верном угле тёмные точки собираются в горизонтальные линии */
function skew(cv){
  const k=Math.min(1,700/cv.width),s=mk(cv.width*k,cv.height*k);s.getContext('2d').drawImage(cv,0,0,s.width,s.height);
  const{W,H,D}=mask(s),P=[];for(let y=0;y<H;y++)for(let x=0;x<W;x++)if(D[y*W+x])P.push(x-W/2,y);
  const score=t=>{const h=new Float64Array(H*2),n=Math.tan(t*Math.PI/180);for(let i=0;i<P.length;i+=2)h[Math.round(P[i+1]+P[i]*n+H/2)]++;let q=0;for(const v of h)q+=v*v;return q};
  let b=0,bs=score(0)*1.02;for(let t=-6;t<=6;t+=.25){const q=score(t);if(q>bs){bs=q;b=t}}if(b)for(let t=b-.2,m=b;t<=m+.21;t+=.05){const q=score(t);if(q>bs){bs=q;b=t}}return b}
function grid({W,H,D}){
  /* вертикали: самые длинные непрерывные тёмные отрезки, с допуском в 2 точки по горизонтали и небольшими разрывами */
  const len=new Int32Array(W),top=new Int32Array(W),bot=new Int32Array(W);
  for(let x=0;x<W;x++){let a=-1,g=0,l=0;for(let y=0;y<=H;y++){const on=y<H&&(D[y*W+x]||(x>0&&D[y*W+x-1])||(x<W-1&&D[y*W+x+1]));
    if(on){if(a<0)a=y;g=0;l=y}else if(a>=0&&(++g>4||y==H)){if(l-a>len[x]){len[x]=l-a;top[x]=a;bot[x]=l}a=-1;g=0}}}
  const mx=Math.max(...len);if(mx<H*.12)return null;
  let v=runs(W,x=>len[x]>mx*.75).map(([a,b])=>[a,b]);
  if(v.length<4)return null;
  const L=v[0][1]+1,R=v[v.length-1][0],xs=[...Array(W).keys()].filter(x=>len[x]>mx*.75),T=Math.min(...xs.map(x=>top[x])),B=Math.max(...xs.map(x=>bot[x]));
  const row=y=>{let s=0;for(let x=L;x<R;x++)if(D[y*W+x]||(y>0&&D[(y-1)*W+x])||(y<H-1&&D[(y+1)*W+x]))s++;return s/(R-L)};
  let h=runs(H,y=>y>=T-3&&y<=B+3&&row(y)>.72);
  return{v,h,T,B}}
/* обрезаем ячейку по тексту */
function ink({W,D},c){let x0=1e9,x1=-1,y0=1e9,y1=-1;for(let y=c.y;y<c.y+c.h;y++)for(let x=c.x;x<c.x+c.w;x++)if(D[y*W+x]){x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y)}
  if(x1<0||y1-y0<4)return null;const p=2;return{x:Math.max(c.x,x0-p),y:Math.max(c.y,y0-p),w:Math.min(c.x+c.w,x1+p+1)-Math.max(c.x,x0-p),h:Math.min(c.y+c.h,y1+p+1)-Math.max(c.y,y0-p)}}
function crop(src,c,k,pad){const o=mk(c.w*k+pad*2,c.h*k+pad*2),x=o.getContext('2d');x.fillStyle='#fff';x.fillRect(0,0,o.width,o.height);x.imageSmoothingQuality='high';x.drawImage(src,c.x,c.y,c.w,c.h,pad,pad,c.w*k,c.h*k);return o}
function textLines({W,D},b){const t=runs(b.h,y=>{for(let x=b.x;x<b.x+b.w;x++)if(D[(b.y+y)*W+x])return true;return false}),o=[];
  for(const[a,z]of t){const l=o[o.length-1];if(l&&(a-l[1]<2||z-a<4||l[1]-l[0]<4))l[1]=z;else o.push([a,z])}
  return o.map(([a,z])=>{const y=Math.max(b.y,b.y+a-2);return{x:b.x,w:b.w,y,h:Math.min(b.y+b.h,b.y+z+3)-y}})}
const words=r=>{const o=[];for(const b of r.data.blocks||[])for(const p of b.paragraphs)for(const l of p.lines)for(const w of l.words)o.push(w);return o};

/* ---- словарь ---- */
const MAP={а:'a',в:'b',с:'c',е:'e',ё:'e',н:'h',к:'k',м:'m',о:'o',р:'p',т:'t',у:'y',х:'x',и:'u',й:'u',п:'n',л:'n',з:'3',б:'6',ч:'4',i:'l','1':'l','0':'o',ь:'b',ы:'bl',я:'r',г:'r',д:'d',ш:'w',щ:'w'};
const skel=s=>[...s.toLowerCase()].map(c=>MAP[c]??c).join('').replace(/[^a-zа-я0-9]/g,'');
function lev(a,b){if(!a.length||!b.length)return Math.max(a.length,b.length);let p=Array.from({length:b.length+1},(_,i)=>i);for(let i=1;i<=a.length;i++){const q=[i];for(let j=1;j<=b.length;j++)q[j]=Math.min(p[j]+1,q[j-1]+1,p[j-1]+(a[i-1]!=b[j-1]));p=q}return p[b.length]}
const sim=(a,b)=>{const m=Math.max(a.length,b.length);return m?1-lev(a,b)/m:0};
const LINES=['kz Black Burn'],BASE={'kz Black Burn':['Black Burn'],'SEBERO Black':['SEBERO Black','SEBERO'],'Хулиган Хард':['Хулиган Хард','Хулиган']};
function dict(rows){const m=new Map;for(const[b,n,r]of rows){const k=b.toLowerCase();if(!m.has(k))m.set(k,{b,f:new Map});m.get(k).f.set(n.toLowerCase()+'|'+(r||'').toLowerCase(),{n,r:r||'',s:skel(n),sr:skel(n+(r||'')),s2:skel(r||'')})}
  return{m,brands:[...LINES,...[...m.values()].map(x=>x.b)].map(b=>({b,s:skel(b)}))}}
const clean=s=>s.replace(/[|~_{}\[\]«»"“”=<>\\]/g,m=>m=='{'?'(':m=='}'?')':' ').replace(/\s+/g,' ').replace(/\(\s+/g,'(').replace(/\s+\)/g,')').trim();
/* «DUFT 259 Хуба Буа» -> {бренд, граммовка, вкус} */
function cut(t){const m=t.match(/^(.*?)(\d{2,4})\s*[-.]?\s*([gдгоаo0a89])?[аa]?(?=\s|\(|$)\s*(.*)$/i);if(!m)return null;
  let n=m[2];const W=['20','25','30','40','50','60','100','125','200','250','500','1000'];
  if(!W.includes(n)&&W.includes(n.slice(0,-1)))n=n.slice(0,-1);return{b:m[1].trim(),w:W.includes(n)?n:null,f:m[4].trim()}}
function match(texts,dc){
  let best=null;
  for(const t of texts){const c=cut(clean(t));if(!c||!c.w)continue;const sb=skel(c.b);
    const br=dc.brands.map(x=>({b:x.b,q:sim(sb,x.s)})).sort((a,b)=>b.q-a.q)[0];if(!br||br.q<.6)continue;
    const F=(BASE[br.b]||[br.b]).flatMap(b=>[...(dc.m.get(b.toLowerCase())?.f.values()||[])]);if(!F.length)continue;
    const mm=c.f.match(/^(.*?)\s*\((.*?)\)?$/),a=skel(c.f),a1=skel(mm?mm[1]:c.f),a2=mm?skel(mm[2]):'';
    const L=F.map(x=>({x,q:a2&&x.s2?sim(a1,x.s)*.75+sim(a2,x.s2)*.25:Math.max(sim(a1,x.s),x.s2?sim(a,x.sr):0)})).sort((p,q)=>q.q-p.q);
    const r={brand:br.b,w:c.w,f:c.f,q:L[0]?.q||0,gap:(L[0]?.q||0)-(L.find(z=>z.x.s!=L[0].x.s)?.q||0),x:L[0]?.x};
    if(!best||r.q>best.q)best=r}
  return best}
/* ---- числа ---- */
const forms=t=>{const s=(t||'').replace(/[^\d,.]/g,'');if(!/\d/.test(s))return[];const m=s.match(/^(.*)[,.](\d{1,2})$/);if(m)return[+(m[1].replace(/\D/g,'')||0)];const n=+s.replace(/\D/g,'');return n>=1000&&n%100==0?[n/100,n]:[n]};
/* common: цены, которые встретились у этой граммовки чаще одного раза */
function quantity(q,p,s,common){
  const r=q&&/^\d+$/.test(q)&&+q>0?+q:null,P=forms(p),S=forms(s),div=(ps)=>{const A=[];for(const a of ps)for(const b of S)if(a>=50&&b>=a&&b%a==0&&b/a<2000)A.push(b/a);return A};
  const own=div(P),usual=div(common);
  if(r!=null&&(own.includes(r)||usual.includes(r)))return{q:r,ok:1};
  const known=P.some(a=>common.includes(a)),c=own.length?Math.min(...own):null;
  if(c&&known)return{q:c,ok:1};
  if(r==null)return c?{q:c,ok:0}:{q:null,ok:0};
  return P.length||S.length?{q:r,ok:0}:{q:r,ok:1}}

/* цена верна, если цена × количество = сумма; иначе берём обычную цену этой граммовки и просим проверить */
function price(q,p,s,cnt){
  const P=forms(p),S=forms(s),top=Object.entries(cnt).sort((a,b)=>b[1]-a[1]||a[0]-b[0]).map(e=>+e[0]),by=(a,b)=>(cnt[b]||0)-(cnt[a]||0)||a-b;
  if(q){const ok=[...new Set([...P,...top.filter(a=>cnt[a]>1)])].filter(a=>S.includes(a*q)).sort(by);if(ok.length)return{v:ok[0],ok:1}}
  if(!P.length&&!S.length&&!top.length)return{v:null,ok:1};
  const near=P.filter(a=>cnt[a]>1).sort(by);
  return near.length?{v:near[0],ok:1}:{v:cnt[top[0]]>1?top[0]:(P.sort(by)[0]??null),ok:0}}

let rus,num;
async function init(opt){if(!rus){const t=Tesseract;[rus,num]=await Promise.all([t.createWorker(['rus','eng'],1,opt),t.createWorker('eng',1,opt)]);await num.setParameters({tessedit_char_whitelist:'0123456789,'})}}
async function read(img,dc,on=()=>{},sig){
  const w0=img.width,k0=w0<1000?1:Math.min(1,2000/w0);let cv=mk(w0*k0,img.height*k0);cv.getContext('2d').drawImage(img,0,0,cv.width,cv.height);
  const a=skew(cv);if(a)cv=rotate(cv,a);
  const M=mask(cv),G=grid(M);if(!G)return{error:'grid'};
  const cw=G.v.slice(0,-1).map((v,i)=>G.v[i+1][0]-v[1]-1);
  const cols=G.v.slice(0,-1).map((v,i)=>({x:v[1]+2,w:cw[i]-2})).filter(c=>c.w>8);
  const ni=cols.reduce((b,c,i)=>c.w>cols[b].w?i:b,0),after=cols.slice(ni+1);if(!after.length)return{error:'grid'};
  const rows=[];for(let i=0;i<G.h.length-1;i++){const y=G.h[i][1]+1,h=G.h[i+1][0]-y;if(h>=9)rows.push({y:y+1,h:h-1})}
  const cell=(r,c)=>({x:c.x,y:r.y,w:c.w,h:r.h}),out=[];
  const K=c=>Math.min(6,Math.max(1.5,34/Math.max(6,c)));
  const digits=async(r,c)=>{const b=ink(M,cell(r,c));if(!b)return'';const k=44/b.h;await num.setParameters({tessedit_pageseg_mode:b.w<b.h*1.1?'10':'7'});
    let t=(await num.recognize(crop(cv,b,k,24))).data.text.trim();if(!t){await num.setParameters({tessedit_pageseg_mode:'8'});t=(await num.recognize(crop(cv,b,k*.7,30))).data.text.trim()}return t.replace(/\s/g,'')};
  const med=[...rows].map(r=>r.h).sort((x,y)=>x-y)[rows.length>>1];
  for(let i=0;i<rows.length;i++){
    if(sig?.aborted)throw{code:'cancelled'};
    const r=rows[i],nc=cell(r,cols[ni]),b=ink(M,nc);if(!b){on(i+1,rows.length);continue}
    const L=textLines(M,b).map(l=>ink(M,l)).filter(Boolean),lh=Math.max(...L.map(l=>l.h)),T=[];
    const rd=async px=>{const d=[];for(const l of L){await rus.setParameters({tessedit_pageseg_mode:l.h>lh*.9&&L.length==1&&l.h>cv.width/28?'6':'7'});
      d.push(...words(await rus.recognize(crop(cv,l,Math.max(1,px/lh),18),{},{blocks:true,text:true})).filter(w=>w.confidence>12||/\d/.test(w.text)))}
      T.push({t:d.map(w=>w.text).join(' '),c:d.length?d.reduce((s,w)=>s+w.confidence,0)/d.length:0})};
    const nums=(async()=>{const z=[];for(const c of[ni?cols[ni-1]:null,after[0],after.length>2?after[after.length-2]:null,after.length>2?after[after.length-1]:null])z.push(c?await digits(r,c):'');return z})();
    await rd(44);let m=match(T.map(t=>t.t),dc);
    if(!m||m.q<.88){await rd(62);m=match(T.map(t=>t.t),dc)}
    const[n,q,p,s]=await nums;
    out.push({n:/^\d+$/.test(n)?+n:null,raw:clean(T.sort((x,y)=>y.c-x.c)[0].t),c:T[0].c,m,q,p,s,box:{x:cols[0].x,y:r.y-2,w:cols[cols.length-1].x+cols[cols.length-1].w-cols[0].x,h:r.h+3}});
    on(i+1,rows.length)}
  return{out,cv,angle:a,rows:rows.length}}
function finish(res){
  const o=[],wt=r=>(r.m?.brand||'')+'|'+(r.m?.w||''),cnt={};
  for(const r of res.out)for(const a of forms(r.p)){const k=wt(r);(cnt[k]??={})[a]=(cnt[k][a]||0)+1}
  for(const r of res.out){
    const common=Object.entries(cnt[wt(r)]||{}).filter(e=>e[1]>1).map(e=>+e[0]);
    const Q=quantity(r.q,r.p,r.s,common),c0=cut(r.raw);
    if(Q.q==null&&!r.p&&!r.s)continue;                     /* шапка и пустые */
    if(!r.n&&!c0&&!r.p)continue;
    let name=r.raw,sure=r.c>=78;const m=r.m;
    if(m&&m.x&&m.q>=.84&&m.gap>=.05){name=`${m.brand} ${m.w}g ${m.x.n}${m.x.r?` (${m.x.r})`:''}`.replace(/(\S)- /g,'$1-');sure=true}
    else if(m)name=`${m.brand} ${m.w}g ${m.f}`;
    else sure=false;
    const C=price(Q.q,r.p,r.s,cnt[wt(r)]||{});
    o.push({n:r.n,name,qty:Q.q,price:C.v,p:r.p,s:r.s,bad:(Q.ok?0:1)|(sure?0:2)|(C.ok?0:4),box:r.box,raw:r.raw,q:m?.q})}
  /* одно и то же дважды: скорее всего ошиблись в названии */
  const seen={};for(const r of o){const k=r.name.toLowerCase();if(seen[k]){seen[k].bad|=2;r.bad|=2}seen[k]=r}
  /* номер строки: восстанавливаем по соседям */
  const ns=o.map(r=>r.n).filter(Boolean),off={};o.forEach((r,i)=>{if(r.n)off[r.n-i]=(off[r.n-i]||0)+1});const e=Object.entries(off).sort((a,b)=>b[1]-a[1])[0];
  if(e&&e[1]>=Math.max(1,ns.length*.8))o.forEach((r,i)=>r.n=i+ +e[0]);else o.forEach(r=>r.n=null);
  return o}
return{read,finish,dict,init,crop,mk}})();
