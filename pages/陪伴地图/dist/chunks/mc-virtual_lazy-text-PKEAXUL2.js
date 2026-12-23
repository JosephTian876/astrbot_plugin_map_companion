import{a as v}from"./chunk-VHWXLXP7.js?v=1.2.0";import"./chunk-EAGU26D7.js?v=1.2.0";import{B as g,a as w,pa as f}from"./chunk-QI2GCUB2.js?v=1.2.0";var b={};w(b,{TextCompanionPanel:()=>_});function a(l){return String(l??"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;")}var y="mc-text-companion-style",S=`
:root[data-render-tier="text"] #view-map .mc-map-top-controls,
:root[data-render-tier="text"] #view-map .mc-map-fab-stack,
:root[data-render-tier="text"] #mc-map-boot-veil,
:root[data-render-tier="text"] #mobile-sheet,
:root[data-render-tier="text"] #mc-mobile-map-rail,
:root[data-render-tier="text"] #mc-mobile-search-fallback,
:root[data-render-tier="text"] #mc-m-search-fallback,
:root[data-render-tier="text"] .mc-ge-search-shell,
:root[data-render-tier="text"] #hud-travel-eta,
:root[data-render-tier="text"] #mc-mobile-measure-bar {
  display: none !important;
}
:root[data-render-tier="text"] .mc-m-top-stack {
  top: calc(8px + env(safe-area-inset-top, 0px));
  right: calc(12px + env(safe-area-inset-right, 0px));
  z-index: 50;
}
.mc-text-companion-panel {
  position: absolute;
  inset: 0;
  z-index: 48;
  overflow-y: auto;
  padding: 1.5rem 1.25rem 2.25rem;
  background: var(--mc-canvas, var(--t-canvas, Canvas));
  color: var(--mc-text, var(--t-text, CanvasText));
  font-family: var(--mc-font-sans, inherit);
}
.mc-tcp-shell {
  max-width: 52rem;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 1rem;
}
.mc-tcp-card {
  background: var(--mc-surface, var(--t-surface, Canvas));
  border: 1px solid var(--mc-line, var(--t-line, ButtonBorder));
  border-radius: var(--mc-radius-panel);
  padding: 1.15rem 1.25rem;
  box-shadow: var(--mc-shadow-sm, var(--t-shadow, none));
}
.mc-tcp-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 0.75rem;
}
.mc-tcp-title {
  margin: 0;
  font-size: 1.25rem;
  line-height: 1.35;
  color: var(--mc-text-strong, var(--t-text-strong, inherit));
  font-family: var(--mc-font-serif, inherit);
}
.mc-tcp-sub {
  margin: 0.25rem 0 0;
  font-size: 0.875rem;
  color: var(--mc-text-soft, var(--t-text-soft, GrayText));
}
.mc-tcp-pills, .mc-tcp-actions, .mc-tcp-tier-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  align-items: center;
}
.mc-tcp-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.22rem 0.65rem;
  border-radius: var(--mc-radius-micro);
  border: 1px solid var(--mc-line, var(--t-line, ButtonBorder));
  background: var(--mc-surface-soft, var(--t-surface-soft, transparent));
  color: var(--mc-text, var(--t-text, inherit));
  font-size: 0.8125rem;
}
.mc-tcp-quote {
  position: relative;
  margin: 0.75rem 0 0;
  padding: 0.65rem 0.85rem 0.65rem 1.25rem;
  background: var(--mc-surface-soft, var(--t-surface-soft, transparent));
  border-radius: var(--mc-radius-control);
  color: var(--mc-text, var(--t-text, inherit));
  font-size: 0.92rem;
  line-height: 1.55;
}
.mc-tcp-quote::before {
  content: "";
  position: absolute;
  left: 0.45rem;
  top: 0.5rem;
  bottom: 0.5rem;
  width: 3px;
  border-radius: var(--mc-radius-pill);
  background: var(--mc-accent, var(--t-accent, Highlight));
  pointer-events: none;
}
.mc-tcp-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr));
  gap: 1rem;
}
.mc-tcp-section-title {
  margin: 0 0 0.65rem;
  font-size: 0.95rem;
  font-weight: 600;
  color: var(--mc-text-strong, var(--t-text-strong, inherit));
}
.mc-tcp-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}
.mc-tcp-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.5rem;
  padding: 0.5rem 0.65rem;
  border-radius: var(--mc-radius-control);
  border: 1px solid var(--mc-line, var(--t-line, ButtonBorder));
  font-size: 0.85rem;
}
.mc-tcp-progress {
  width: 100%;
  height: 0.45rem;
  border-radius: var(--mc-radius-pill);
  background: var(--mc-line, var(--t-line, ButtonBorder));
  overflow: hidden;
  margin: 0.5rem 0;
}
.mc-tcp-progress-bar {
  height: 100%;
  background: var(--mc-accent-solid, var(--t-accent-solid, Highlight));
}
.mc-tcp-tier-btn.is-active {
  background: var(--mc-accent-solid, var(--t-accent-solid, Highlight));
  color: var(--mc-on-solid, var(--t-on-solid, HighlightText));
  border-color: transparent;
}
`;function C(l){if(!l?.head||l.getElementById(y))return;let e=l.createElement("style");e.id=y,e.textContent=S,l.head.appendChild(e)}var T=["slot-tier0-canvas","slot-tier1-maplibre","slot-tier2-china","slot-tier3-cesium"],_=class{constructor(e=null,{store:t=null,apiClient:r=null,onSwitchTier:n=null,doc:s=null}={}){this.app=e,this.store=t,this.apiClient=r,this.onSwitchTier=n,this.doc=s,this.host=null,this.el=null,this.mounted=!1,this._summary=null,this._lastStateSig="",this._hiddenMapEls=[],this._onClick=null}_doc(){return this.doc||(typeof document<"u"?document:null)}mount(e){let t=this._doc();if(!t||!e)return null;if(C(t),this.mounted&&this.host===e&&this.el)return this.el;this.unmount(),this.host=e,this._hiddenMapEls=[];for(let n of T){let s=t.getElementById(n);s&&!s.hidden&&(s.hidden=!0,this._hiddenMapEls.push(s))}let r=t.createElement("section");return r.id="mc-text-companion-panel",r.className="mc-text-companion-panel",r.setAttribute("aria-label","\u7EAF\u6587\u5B57\u966A\u4F34\u6A21\u5F0F"),this._onClick=n=>this._handleClick(n),r.addEventListener("click",this._onClick),e.appendChild(r),this.el=r,this.mounted=!0,this.render(this.store?.state||{}),r}unmount(){this.el&&(this._onClick&&this.el.removeEventListener("click",this._onClick),this.el.remove?.());for(let e of this._hiddenMapEls)e.hidden=!1;this._hiddenMapEls=[],this.el=null,this.host=null,this.mounted=!1,this._read=this._summary=this._lastStateSig=this._rendered=null}async refreshSummary(){if(!this.apiClient||typeof this.apiClient.getTextSummary!="function")return null;let e=this.store?.state||{},t=this.store?.target,r=this._read={},n=()=>this.mounted&&this._read===r&&this.store?.target===t;this._lastStateSig=this._signature(e);try{let s=await this.apiClient.getTextSummary({scope:e.scope||"private",role_id:e.world?.role_id||"",world_id:e.world?.world_id||""});if(!n())return null;if(!s||typeof s!="object"||s.world_id&&s.world_id!==e.world?.world_id||s.role_id&&s.role_id!==e.world?.role_id||s.scope&&s.scope!==e.scope||s.place_id&&s.place_id!==e.scene_snapshot?.place_id)throw new Error("\u5730\u70B9\u5DF2\u53D8\u5316\u3002");return this._summary=s,this._loadError=!1,this.render(this.store?.state||{}),s}catch{return n()&&(this._loadError=!0,this.render(this.store?.state||{})),null}}_signature(e){let t=e.scene_snapshot||{};return JSON.stringify([e.authEpoch,e.scope,e.world?.role_id,e.world?.world_id,t.place_id,t.room_id,t.status])}syncState(e=null){if(!this.mounted)return;let t=e||this.store?.state||{},r=this._signature(t);r!==this._lastStateSig&&(this._lastStateSig=r,this._summary=this._read=null,this._loadError=!1,this.refreshSummary()),this.render(t)}_buildViewModel(e={}){let t=this._summary||{},r=e.scene_snapshot||{},n=String(e.scope||t.scope||"private").toLowerCase()==="group",s=r.weather||t.weather||{},o=["commuting","in_transit"].includes(r.status)?r.transit||t.transit:null,c=e.indoor_spaces?.find(m=>m.place_id===r.place_id&&(!r.indoor_space_id||r.indoor_space_id===m.space_id)),u=n?[]:(c?.rooms||[]).map(m=>({room_id:m.room_id,name:m.name,is_current:!o&&m.room_id===r.room_id,furniture_count:m.furniture?.length||0}));return{isGroup:n,roleName:r.role_name||t.role_name||e.world?.role_name||"\u4F60\u7684\u4F19\u4F34",worldName:e.world?.name||t.world_name||"\u966A\u4F34\u4E16\u754C",placeName:r.place_name||t.place_name||"\u5F53\u524D\u5730\u70B9",cityLabel:r.city||r.region||t.city||t.region||"",roomName:r.status==="commuting"?"":r.room_name||t.room_name||"",roomAtmosphere:n?"":t.room_atmosphere||"",recentRoomChange:n?"":t.recent_room_change||"",localTime:r.local_time_label||t.local_time_label||"",weatherText:`${s.condition||"\u6674\u6717"} ${Number.isFinite(Number(s.temperature_c))?`${Math.round(Number(s.temperature_c))}\xB0C`:""}`.trim(),solarPhase:r.solar_phase||t.solar_phase||"",activity:r.activity||t.activity||"\u4F11\u606F\u4E2D",statusLine:r.status_line||t.status_line||"",moodLabel:r.mood_label||t.mood_label||"",coPresent:n?!1:!!(r.co_present??t.co_present),distanceLabel:n?"":String(r.distance_arc?.label||t.distance_arc?.label||""),pastVisitHint:n?"":String(t.past_visit_hint||""),transit:o&&typeof o=="object"?o:null,itinerary:n?[]:this.app?.itineraryPanel?.view?.legs||t.itinerary||e.itinerary||[],currentSpace:c,recentDiary:!n&&Array.isArray(t.recent_diary)?t.recent_diary:[],recentAlbum:n?[]:Array.isArray(t.recent_album)?t.recent_album:[],rooms:u,places:Array.isArray(t.places)&&t.places.length?t.places:e.places||[],activeTier:e.requestedRenderTier||e.renderTier||"text"}}render(e={}){if(!this.el)return;let t=this._buildViewModel(e),r=["full","flat","text","auto"].map(i=>{let p=t.activeTier===i||i==="text"&&t.activeTier!=="auto"&&t.activeTier!=="full"&&t.activeTier!=="flat",d=f[i]||{shortLabel:i,desc:""};return`<button type="button" class="mc-btn mc-btn-sm mc-tcp-tier-btn${p?" is-active":""}" data-tcp-tier="${a(i)}" title="${a(d.desc)}">${a(d.shortLabel)}</button>`}).join(""),n=t.transit?g(t.transit.active_leg_mode||t.transit.mode):null,s=t.transit?`<section class="mc-tcp-card" aria-label="\u6B63\u5728\u901A\u52E4">
          <h3 class="mc-tcp-section-title">${n.icon} \u6B63\u5728\u524D\u5F80 ${a(t.transit.to_place_name||"\u4E0B\u4E00\u7AD9")}</h3>
          <div class="mc-tcp-sub">${a(t.transit.from_place_name||"")} \u2192 ${a(t.transit.to_place_name||"")} \xB7 ${a(t.transit.mode_label||n.label)} \xB7 \u9884\u8BA1 ${a(t.transit.eta_minutes??1)} \u5206\u949F</div>
          <div class="mc-tcp-progress"><div class="mc-tcp-progress-bar" style="width:${Math.max(4,Math.min(100,Math.round((Number(t.transit.progress)||0)*100)))}%"></div></div>
          <div class="mc-tcp-actions"><button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-tcp-action="arrive">\u7ACB\u5373\u62B5\u8FBE</button></div>
        </section>`:"",o=this.app?.itineraryPanel?.view,c=o?.target&&o.target===this.store.target&&e.itinerary_version===1;this._plan=c?o:null;let u=t.itinerary.length?'<ul class="mc-tcp-list">'+t.itinerary.map(i=>{let p=[i.place_name||i.title,i.room_name].filter(Boolean).map(a).join(" \xB7 "),d=c&&i.status==="planned"&&i.id&&!this.app.itineraryPanel.failed;return'<li class="mc-tcp-item"><span><strong>'+p+"</strong> "+a(i.scheduled_time||"")+"</span>"+(d?'<button type="button" class="mc-btn mc-btn-sm" data-tcp-leg="'+a(i.id)+'">\u6309\u8BA1\u5212\u51FA\u53D1</button>':"")+"</li>"}).join("")+"</ul>":'<p class="mc-tcp-sub">\u5F53\u524D\u6CA1\u6709\u5F85\u51FA\u53D1\u7684\u5B89\u6392\u3002</p>';this._roomTarget=this.store?.target,this._roomSpace=t.currentSpace;let m=t.rooms.length?`<div class="mc-tcp-pills">${t.rooms.slice(0,10).map(i=>`<button type="button" class="mc-btn mc-btn-sm${i.is_current?" mc-btn-primary":""}" data-tcp-room="${a(i.room_id)}">${i.is_current?"\u25CF ":""}${a(i.name)}\uFF08${a(i.furniture_count??0)}\uFF09</button>`).join("")}</div>`:'<p class="mc-tcp-sub">\u5F53\u524D\u5730\u70B9\u6682\u65E0\u5BA4\u5185\u623F\u95F4\u5E73\u9762\u3002</p>',x=t.recentDiary.length||t.recentAlbum.length?`<ul class="mc-tcp-list">${t.recentDiary.slice(0,4).map(i=>{let p=i.title||i.place_name||"\u8DB3\u8FF9",d=String(i.text||i.summary||i.slice_text||"").trim().slice(0,64),$=i.time_label?` \xB7 ${a(i.time_label)}`:"";return`<li class="mc-tcp-item"><span>\u270D\uFE0F <strong>${a(p)}</strong>${$}${d?` \u2014 ${a(d)}`:""}</span></li>`}).join("")}${t.recentAlbum.slice(0,3).map(i=>`<li class="mc-tcp-item"><span>\u{1F4F7} <strong>${a(i.place_name||i.city||"\u7559\u5F71")}</strong> ${a(String(i.caption||"").slice(0,42))}</span></li>`).join("")}</ul>`:'<p class="mc-tcp-sub">\u8FD8\u6CA1\u6709\u8BB0\u5F55\u4E0B\u8FD1\u671F\u65E5\u8BB0\u6216\u7559\u5F71\u3002</p>',h=`<div class="mc-tcp-shell">
      ${this._loadError?'<p class="mc-tcp-sub" role="status">\u6458\u8981\u6682\u65F6\u65E0\u6CD5\u66F4\u65B0\uFF0C\u8BF7\u70B9\u300C\u5237\u65B0\u52A8\u6001\u300D\u91CD\u8BD5\u3002</p>':""}
      <header class="mc-tcp-card">
        <div class="mc-tcp-head">
          <div>
            <h2 class="mc-tcp-title">${a(t.roleName)} \xB7 ${a(t.placeName)}${t.roomName?`\uFF08${a(t.roomName)}\uFF09`:""}</h2>
            <p class="mc-tcp-sub">${a(t.worldName)}${t.cityLabel?` \xB7 ${a(t.cityLabel)}`:""}${t.localTime?` \xB7 ${a(t.localTime)}`:""}</p>
          </div>
          <div class="mc-tcp-tier-row" role="group" aria-label="\u6E32\u67D3\u6863\u4F4D\u5207\u6362">${r}</div>
        </div>
        <div class="mc-tcp-pills" style="margin-top:0.75rem;">
          <span class="mc-tcp-pill">\u{1F324}\uFE0F ${a(t.weatherText)}</span>
          <span class="mc-tcp-pill">\u2728 ${a(t.activity)}</span>
          ${t.moodLabel?`<span class="mc-tcp-pill">\u{1F4AD} ${a(t.moodLabel)}</span>`:""}
          ${t.coPresent?'<span class="mc-tcp-pill">\u{1F91D} \u6B63\u5728\u540C\u884C</span>':""}
          ${t.distanceLabel?`<span class="mc-tcp-pill">\u2708\uFE0F ${a(t.distanceLabel)}</span>`:""}
          ${t.pastVisitHint?`<span class="mc-tcp-pill">\u{1FAE7} ${a(t.pastVisitHint)}</span>`:""}
        </div>
        ${t.statusLine?`<p class="mc-tcp-quote">${a(t.statusLine)}</p>`:""}
        ${t.roomAtmosphere?`<p class="mc-tcp-sub" style="margin-top:0.5rem;">\u{1F3E1} \u623F\u95F4\u6C1B\u56F4\uFF1A${a(t.roomAtmosphere)}</p>`:""}
        ${t.recentRoomChange?`<p class="mc-tcp-sub">\u{1FA84} \u6700\u8FD1\u6539\u52A8\uFF1A${a(t.recentRoomChange)}</p>`:""}
        <div class="mc-tcp-actions" style="margin-top:0.85rem;">
          ${t.isGroup?"":`<button type="button" class="mc-btn mc-btn-primary mc-btn-sm" data-tcp-action="join">\u540C\u884C</button>
          <button type="button" class="mc-btn mc-btn-sm" data-tcp-action="observe">\u65C1\u89C2</button>`}
          <button type="button" class="mc-btn mc-btn-sm" data-tcp-action="scene">\u6B64\u523B\u573A\u666F</button>
          <button type="button" class="mc-btn mc-btn-sm" data-tcp-action="refresh">\u5237\u65B0\u52A8\u6001</button>
        </div>
      </header>
      ${t.isGroup?"":'<div id="mc-tcp-sky-ribbon-slot" class="mc-tcp-sky-ribbon-slot"></div>'}
      ${s}
      ${t.isGroup?"":`<div class="mc-tcp-grid">
        <section class="mc-tcp-card"><h3 class="mc-tcp-section-title">\u{1F5D3}\uFE0F \u4ECA\u65E5\u884C\u7A0B</h3>${u}</section>
        <section class="mc-tcp-card"><h3 class="mc-tcp-section-title">\u{1F3E1} \u623F\u95F4\u52A8\u6001</h3>${m}</section>
      </div>
      <section class="mc-tcp-card"><h3 class="mc-tcp-section-title">\u{1F4D3} \u8FD1\u671F\u65E5\u8BB0\u4E0E\u8DB3\u8FF9</h3>${x}</section>`}
    </div>`;if(h!==this._rendered&&(this._rendered=h,this.el.innerHTML=h,!t.isGroup)){let i=this.el.querySelector?.("#mc-tcp-sky-ribbon-slot");i&&v(i,e,{onOpenQuickChat:p=>this.app?.mobileUx?.bridge?.openQuickChat?.(p)||!1,apiClient:this.apiClient,store:this.store,onToast:(p,d)=>this.app?.ui?.toast?.(p,d)})}}_handleClick(e){let t=e.target?.closest?.("button");if(!t||t.isConnected===!1||this._roomTarget!==this.store?.target)return;let r=t.getAttribute("data-tcp-leg");if(r){this.app.itineraryPanel?.startLeg(r,this._plan);return}let n=t.getAttribute("data-tcp-tier");if(n){this.onSwitchTier?.(n);return}let s=t.getAttribute("data-tcp-travel");if(s){this.app?.startTravel?.(s);return}let o=t.getAttribute("data-tcp-room");if(o){t.isConnected&&this._roomTarget===this.store?.target&&this.store?.state?.scene_snapshot?.place_id===this._roomSpace?.place_id&&this.app?.inviteToIndoorRoom?.(o,this._roomSpace);return}let c=t.getAttribute("data-tcp-action");c==="join"?this.app?.performPresenceAction?.("join"):c==="observe"?this.app?.performPresenceAction?.("observe"):c==="arrive"?this.app?.arriveTravel?.():c==="scene"?this.app?.switchView?.("scene"):c==="refresh"&&(this.refreshSummary(),this.app?.itineraryPanel?.refresh({silent:!1}))}};var k={"text-companion-panel.js":b};function N(l){return k[l]}export{k as MODULES,N as getModule};
