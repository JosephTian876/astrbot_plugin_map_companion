import{O as p}from"./chunk-WDGJN5H5.js?v=1.2.0";function S(){return Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join("")}function k(n,i=p.target){let e=document.createElement("dialog");e.className="mc-review",e.setAttribute("aria-label",n),e.innerHTML=`
    <div class="mc-review-content">
      <h2></h2>
      <div class="mc-review-fields"></div>
      <div class="mc-review-preview"></div>
      <p role="status" aria-live="polite"></p>
    </div>
    <div class="mc-review-actions">
      <button type="button" class="mc-btn" autofocus>\u53D6\u6D88</button>
      <button type="button" class="mc-btn mc-btn-primary" disabled>\u9884\u89C8</button>
    </div>`,e.querySelector("h2").textContent=n;let t=e.querySelector(".mc-review-fields"),o=e.querySelector(".mc-review-preview"),s=e.querySelector("[role=status]"),[b,a]=e.querySelectorAll("button"),l,u=!1,v=0,d=()=>e.open&&p.target===i,w=p.subscribe(()=>{d()||e.close()});e.addEventListener("close",()=>{w(),e.remove()},{once:!0}),b.onclick=()=>e.close(),e.addEventListener("keydown",c=>c.stopPropagation());function C(c,r,m,f){v++,l=r&&{handler:r,message:m,committing:f},a.textContent=c,a.disabled=u||!r}async function x(c,r="\u6B63\u5728\u51C6\u5907\u9884\u89C8\u2026",m=!1){if(u||!d()||!c)return;u=!0;let f=v,y=()=>d()&&v===f;a.disabled=!0,t.inert=m,b.textContent=m?"\u5173\u95ED":"\u53D6\u6D88",s.textContent=r;try{await c(y),s.textContent===r&&(s.textContent="")}catch(g){y()&&(s.textContent=g.message||"\u64CD\u4F5C\u672A\u5B8C\u6210\uFF0C\u8BF7\u91CD\u8BD5")}finally{u=!1,t.inert=!1,a.disabled=!l,b.textContent="\u53D6\u6D88"}}return a.onclick=()=>x(l?.handler,l?.message,l?.committing),document.body.appendChild(e),e.showModal(),{dialog:e,fields:t,preview:o,status:s,run:x,active:d,next:C}}function q(n,i,e=!1){let t=document.createElement("label"),o=document.createElement("input");return o.type="checkbox",o.checked=e,t.append(o,document.createTextNode(i)),n.append(t),o}function E(n,i,e="p"){let t=document.createElement(e);return t.textContent=i,n.append(t),t}export{S as a,k as b,q as c,E as d};
