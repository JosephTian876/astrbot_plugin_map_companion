function u(o){return String(o??"").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;")}var F=Object.freeze([{id:"living",label:"\u5BA2\u5385 / \u8D77\u5C45"},{id:"bedroom",label:"\u5367\u5BA4 / \u5BDD\u5C45"},{id:"study",label:"\u4E66\u623F / \u9605\u89C8"},{id:"music",label:"\u7434\u623F / \u97F3\u4E50\u5BA4"},{id:"atelier",label:"\u753B\u5BA4 / \u624B\u4F5C"},{id:"tea",label:"\u8336\u5BA4 / \u548C\u5BA4"},{id:"kitchen",label:"\u53A8\u623F / \u5907\u9910"},{id:"dining",label:"\u9910\u5385 / \u4F1A\u5BA2"},{id:"balcony",label:"\u9633\u53F0 / \u9633\u5149\u623F"},{id:"courtyard",label:"\u5EAD\u9662 / \u82B1\u56ED"},{id:"observatory",label:"\u89C2\u661F\u5BA4 / \u9732\u53F0"},{id:"alchemy",label:"\u5DE5\u574A / \u5B9E\u9A8C\u5BA4"},{id:"hallway",label:"\u7384\u5173 / \u8D70\u5ECA"}]),A=Object.freeze([{id:"top",label:"\u4E0A\u5899\u95E8"},{id:"bottom",label:"\u4E0B\u5899\u95E8"},{id:"left",label:"\u5DE6\u5899\u95E8"},{id:"right",label:"\u53F3\u5899\u95E8"}]);function v(o){return String(o||"").replace(/\s*[\(（][^)）]*[\)）]\s*/g,"").trim()||String(o||"")}function M(o,a,l,t,n,{stroke:e,fill:i,wood:c,fabric:d,accent:s}){switch(o){case"coffee_bar":return`
        <rect x="${a}" y="${l}" width="${t}" height="${n}" rx="4" fill="${c}" stroke="${e}" stroke-width="1.4" opacity="0.92" />
        <rect x="${a+6}" y="${l+5}" width="${Math.min(34,t*.28)}" height="${Math.max(10,n-10)}" rx="3" fill="${i}" stroke="${e}" stroke-width="1" />
        <circle cx="${a+t*.56}" cy="${l+n*.5}" r="${Math.min(6,n*.22)}" fill="var(--mc-surface-raised)" stroke="${e}" stroke-width="0.9" />
        <circle cx="${a+t*.74}" cy="${l+n*.5}" r="${Math.min(5,n*.18)}" fill="var(--mc-surface-raised)" stroke="${e}" stroke-width="0.9" />
        <line x1="${a+4}" y1="${l+n-4}" x2="${a+t-4}" y2="${l+n-4}" stroke="${s}" stroke-width="1.2" opacity="0.55" />
      `;case"round_table":{let r=a+t*.5,p=l+n*.5,b=Math.max(8,Math.min(t,n)*.34);return`
        <circle cx="${a+6}" cy="${p}" r="5" fill="${d}" stroke="${e}" stroke-width="0.9" />
        <circle cx="${a+t-6}" cy="${p}" r="5" fill="${d}" stroke="${e}" stroke-width="0.9" />
        <circle cx="${r}" cy="${p}" r="${b}" fill="${c}" stroke="${e}" stroke-width="1.3" opacity="0.92" />
        <circle cx="${r-4}" cy="${p-2}" r="2.6" fill="var(--mc-surface-raised)" stroke="${e}" stroke-width="0.7" />
        <circle cx="${r+4}" cy="${p+3}" r="2.2" fill="var(--mc-surface-raised)" stroke="${e}" stroke-width="0.7" />
      `}case"stage":return`
        <path d="M ${a} ${l+6} Q ${a+t*.5} ${l-4} ${a+t} ${l+6} L ${a+t} ${l+n-6} Q ${a+t*.5} ${l+n+4} ${a} ${l+n-6} Z" fill="${c}" fill-opacity="0.34" stroke="${e}" stroke-width="1.5" />
        <line x1="${a+12}" y1="${l+n-12}" x2="${a+t-12}" y2="${l+n-12}" stroke="${s}" stroke-width="1.3" stroke-dasharray="5 3" opacity="0.7" />
        <line x1="${a+24}" y1="${l+n-6}" x2="${a+t-24}" y2="${l+n-6}" stroke="${e}" stroke-width="0.9" opacity="0.55" />
      `;case"display_shelf":return`
        <rect x="${a}" y="${l}" width="${t}" height="${n}" rx="3" fill="${i}" stroke="${e}" stroke-width="1.3" />
        <line x1="${a+3}" y1="${l+n*.5}" x2="${a+t-3}" y2="${l+n*.5}" stroke="${e}" stroke-width="0.9" />
        <rect x="${a+7}" y="${l+4}" width="${Math.max(8,t*.22)}" height="${Math.max(6,n*.32)}" rx="1.5" fill="${s}" fill-opacity="0.35" stroke="${e}" stroke-width="0.7" />
        <rect x="${a+t*.42}" y="${l+4}" width="${Math.max(8,t*.22)}" height="${Math.max(6,n*.32)}" rx="1.5" fill="${c}" fill-opacity="0.45" stroke="${e}" stroke-width="0.7" />
        <circle cx="${a+t*.82}" cy="${l+n*.72}" r="${Math.min(4.5,n*.18)}" fill="var(--mc-window-glow)" stroke="${e}" stroke-width="0.7" />
      `;case"bench":return`
        <rect x="${a}" y="${l}" width="${t}" height="${n}" rx="4" fill="${c}" stroke="${e}" stroke-width="1.3" opacity="0.88" />
        <line x1="${a+4}" y1="${l+n*.34}" x2="${a+t-4}" y2="${l+n*.34}" stroke="${e}" stroke-width="0.8" opacity="0.55" />
        <line x1="${a+4}" y1="${l+n*.68}" x2="${a+t-4}" y2="${l+n*.68}" stroke="${e}" stroke-width="0.8" opacity="0.55" />
      `;default:return""}}async function D(o,{apiClient:a,store:l,worldId:t=null}={}){if(!o||!a||!l)return null;let n=await a.post("/indoor/ensure",{place_id:o,world_id:t||l.state?.world?.world_id,role_id:l.state?.world?.role_id,scope:l.state?.scope||"private"});if(n){l.applyLivePatch(n,"indoor_ensure");let e=n.indoor_space?.space_id||null;e&&l.set({activeView:"indoor",activeIndoorSpaceId:e,activeIndoorFloorId:null,inspectedRoomId:null},"indoor_ensure_switch")}return n}function R({space:o,snap:a,roleName:l,companionSpace:t,isCommuting:n}){let e=v(a?.place_name||"\u57CE\u4E2D\u522B\u5904"),i=a?.city?`${a.city} \xB7 `:"",c=a?.transit||null,d=v(c?.to_place_name||c?.to_city||e),s=c?.mode_label?`\u4E58${c.mode_label}`:"",r=n?`\u6B63\u5728${s}\u524D\u5F80\u300C${d}\u300D\u7684\u9014\u4E2D`:`\u76EE\u524D\u5728 ${i}${e}${a?.room_name?` \xB7 ${a.room_name}`:""}`,p=!!(!n&&!t&&a?.place_id),b=p?`<button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-indoor-ensure-current-place" data-ensure-place-indoor="${u(a.place_id)}">\u2728 \u5C55\u5F00\u300C${u(e)}\u300D\u5BA4\u5185\u5E73\u9762</button>`:"",$=t?`\u{1F4CD} \u524D\u5F80TA\u6240\u5728\u7A7A\u95F4\uFF08${t.name}\uFF09`:"\u{1F5FA}\uFE0F \u53BB\u5730\u56FE\u770B\u770BTA\u5728\u54EA\u91CC",f=p?"mc-btn mc-btn-sm":"mc-btn mc-btn-sm mc-btn-primary";return`
    <div class="mc-unoccupied-banner" id="mc-indoor-unoccupied-banner" role="status">
      <div class="mc-unoccupied-banner-text">
        <span class="mc-unoccupied-dot" aria-hidden="true"></span>
        <span class="mc-unoccupied-banner-copy"><strong>\u5F53\u524D\u7A7A\u7F6E</strong> \xB7 ${u(l)} ${u(r)}</span>
      </div>
      <div class="mc-unoccupied-banner-actions">
        ${b}
        <button type="button" class="${f}" id="btn-indoor-goto-companion-space" data-target-space="${u(t?.space_id||"")}">
          ${u($)}
        </button>
      </div>
    </div>
  `}function I({activeSpace:o,floors:a,allRooms:l,activeFloorId:t,activeRoom:n,roomPickerBlock:e,aiRemodelBusy:i=!1,aiRemodelNotice:c=null}){let d=a.map(m=>`<option value="${u(m.floor_id)}" ${m.floor_id===t?"selected":""}>${u(m.label||m.floor_id)}</option>`).join(""),s=m=>F.map(h=>`<option value="${u(h.id)}" ${h.id===m?"selected":""}>${u(h.label)}</option>`).join(""),r=String(n?.door?.orientation||"bottom").toLowerCase(),p=A.map(m=>`<button type="button" class="mc-btn mc-btn-sm ${r===m.id?"mc-btn-primary":"mc-btn-quiet"}" data-arch-door="${m.id}">${m.label}</button>`).join(""),b=c?`<div class="mc-arch-ai-result">
         <div class="mc-arch-ai-summary">\u2728 ${u(c.summary||"\u5DF2\u751F\u6210\u6539\u9020\u9884\u89C8")}</div>
         ${Array.isArray(c.changes)&&c.changes.length?`<ul class="mc-arch-ai-list">${c.changes.map(m=>`<li>${u(m)}</li>`).join("")}</ul>`:""}
         <div class="mc-hint">${c.stale?"\u5E03\u5C40\u5DF2\u53D8\u5316\uFF0C\u6B64\u9884\u89C8\u4EC5\u4F9B\u6BD4\u8F83\u3002\u8BF7\u91CD\u65B0\u751F\u6210\u3002":"\u9884\u89C8\u5C1A\u672A\u5E94\u7528\uFF0C\u52A0\u5165\u8349\u7A3F\u540E\u4ECD\u53EF\u64A4\u9500\u3002"}</div>
         <button type="button" class="mc-btn mc-btn-sm" data-action="arch-apply-preview" ${c.stale?"disabled":""}>\u5E94\u7528\u9884\u89C8</button>
       </div>`:"",$=Array.isArray(o?.viewbox)?o.viewbox.map(Number):String(o?.viewbox||"0 0 640 440").trim().split(/\s+/).map(Number),f=Math.max(640,Number.isFinite($[2])&&$[2]>0?$[2]:640),y=Math.max(440,Number.isFinite($[3])&&$[3]>0?$[3]:440),g=Math.max(120,Math.round(f-104)),w=Math.max(112,Math.round(y-104)),x=Math.max(160,Math.round(f-48)),_=Math.max(140,Math.round(y-72)),k=n?`
      ${e}
      <div class="mc-indoor-studio-block">
        <div class="mc-studio-subhead">
          <span>\u{1F4D0} \u623F\u95F4\u7ED3\u6784\u4E0E\u5C3A\u5BF8\uFF088px \u7F51\u683C\u5BF9\u9F50\uFF09</span>
          <button type="button" class="mc-btn mc-btn-sm mc-btn-ghost" data-action="arch-delete-room" ${l.length<=1?"disabled":""} title="\u5220\u9664\u5F53\u524D\u623F\u95F4\uFF08\u81F3\u5C11\u4FDD\u7559 1 \u95F4\uFF09">\u{1F5D1} \u5220\u9664</button>
        </div>
        <div class="mc-arch-grid-2">
          <label class="mc-arch-field">
            <span>\u623F\u95F4\u540D\u79F0</span>
            <input type="text" class="mc-input mc-input-sm" data-arch-field="name" value="${u(n.name||"")}" maxlength="28" />
          </label>
          <label class="mc-arch-field">
            <span>\u623F\u95F4\u7C7B\u578B</span>
            <select class="mc-select mc-select-compact" data-arch-field="kind">${s(n.kind)}</select>
          </label>
        </div>
        <div class="mc-arch-grid-4">
          <label class="mc-arch-field">
            <span>X</span>
            <input type="number" step="8" min="24" max="${g}" class="mc-input mc-input-sm" data-arch-field="x" value="${Math.round(Number(n.x||32))}" />
          </label>
          <label class="mc-arch-field">
            <span>Y</span>
            <input type="number" step="8" min="40" max="${w}" class="mc-input mc-input-sm" data-arch-field="y" value="${Math.round(Number(n.y||48))}" />
          </label>
          <label class="mc-arch-field">
            <span>\u5BBD W</span>
            <input type="number" step="8" min="80" max="${x}" class="mc-input mc-input-sm" data-arch-field="w" value="${Math.round(Number(n.w||240))}" />
          </label>
          <label class="mc-arch-field">
            <span>\u9AD8 H</span>
            <input type="number" step="8" min="72" max="${_}" class="mc-input mc-input-sm" data-arch-field="h" value="${Math.round(Number(n.h||168))}" />
          </label>
        </div>
        <div class="mc-arch-field">
          <span>\u95E8\u6247\u6240\u5728\u5899\u9762</span>
          <div class="mc-arch-door-row">${p}</div>
        </div>
      </div>
    `:'<p class="mc-hint">\u8BF7\u5148\u5728\u5DE6\u4FA7\u5E73\u9762\u56FE\u9009\u62E9\u4E00\u4E2A\u623F\u95F4\u8FDB\u884C\u7ED3\u6784\u5FAE\u8C03\u3002</p>';return`
    <div class="mc-indoor-studio-block mc-arch-ai-card">
      <div class="mc-studio-subhead">
        <span>\u2728 \u4E00\u53E5\u8BDD AI \u8F85\u52A9\u6539\u9020\u6237\u578B</span>
        <span class="mc-badge mc-badge-accent">\u8349\u7A3F\u9884\u89C8</span>
      </div>
      <textarea class="mc-input mc-arch-ai-input" rows="2" data-role="arch-ai-prompt" aria-label="\u6539\u9020\u8981\u6C42" placeholder="\u4F8B\u5982\uFF1A\u4E8C\u697C\u52A0\u4E00\u95F4\u548C\u98CE\u8336\u5BA4\uFF0C\u628A\u4E66\u623F\u6539\u6210\u5E26\u4E09\u89D2\u94A2\u7434\u7684\u7434\u623F\uFF0C\u5730\u9762\u6362\u4EBA\u5B57\u62FC\u6728"></textarea>
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
        <span class="mc-hint" style="margin:0;">\u751F\u6210\u540E\u4EC5\u9884\u89C8\uFF0C\u70B9\u300C\u{1F4BE} \u4FDD\u5B58\u4FEE\u6539\u300D\u624D\u751F\u6548</span>
        <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" data-action="arch-ai-remodel" ${i?"disabled":""}>
          ${i?"\u6B63\u5728\u6784\u601D\u65B9\u6848\u2026":"\u2728 \u751F\u6210\u6539\u9020\u9884\u89C8"}
        </button>
      </div>
      ${b}
    </div>

    ${k}

    <div class="mc-indoor-studio-block">
      <div class="mc-studio-subhead">
        <span>\uFF0B \u65B0\u589E\u623F\u95F4</span>
        <span class="mc-badge">${l.length} \u95F4\u623F</span>
      </div>
      <div class="mc-arch-grid-2">
        <input type="text" class="mc-input mc-input-sm" data-role="arch-new-room-name" placeholder="\u623F\u95F4\u540D\uFF08\u5982 \u661F\u7A7A\u7434\u623F / \u9633\u5149\u8336\u5BA4\uFF09" maxlength="28" />
        <select class="mc-select mc-select-compact" data-role="arch-new-room-kind">${s("music")}</select>
      </div>
      <div style="display:flex;gap:6px;align-items:center;">
        <select class="mc-select mc-select-compact" data-role="arch-new-room-floor" style="flex:1;">${d}</select>
        <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" data-action="arch-add-room">\uFF0B \u6DFB\u52A0\u5230\u8349\u7A3F</button>
      </div>
    </div>
  `}function q(o,{activeSpace:a,activeRoom:l,callbacks:t}){if(!o)return;o.querySelectorAll("[data-arch-field]").forEach(e=>{e.addEventListener("change",()=>{if(!l)return;let i=e.getAttribute("data-arch-field"),c=["x","y","w","h"].includes(i)?Number(e.value):e.value;t.onDraftRoomUpdate?.(l.room_id,{[i]:c})})}),o.querySelectorAll("[data-arch-door]").forEach(e=>{e.addEventListener("click",()=>{l&&t.onDraftRoomUpdate?.(l.room_id,{doorOrientation:e.getAttribute("data-arch-door")})})}),o.querySelector('[data-action="arch-delete-room"]')?.addEventListener("click",()=>{l&&t.onDraftDeleteRoom?.(l.room_id)}),o.querySelector('[data-action="arch-add-room"]')?.addEventListener("click",()=>{let e=o.querySelector('[data-role="arch-new-room-name"]'),i=o.querySelector('[data-role="arch-new-room-kind"]'),c=o.querySelector('[data-role="arch-new-room-floor"]'),d=e?.value?.trim()||"\u65B0\u5EFA\u623F\u95F4",s=i?.value||"living",r=c?.value||"F1";t.onDraftAddRoom?.(r,{name:d,kind:s})});let n=o.querySelector('[data-role="arch-ai-prompt"]');n&&(n.value=t.aiPrompt||"",n.addEventListener("input",()=>t.onPromptInput?.(n.value))),o.querySelector('[data-action="arch-apply-preview"]')?.addEventListener("click",()=>t.onApplyPreview?.()),o.querySelector('[data-action="arch-ai-remodel"]')?.addEventListener("click",()=>{let e=o.querySelector('[data-role="arch-ai-prompt"]'),i=e?.value?.trim()||"";if(!i){e?.focus?.();return}t.onAiRemodelRequest?.(i,a?.space_id)})}function S(o,a,l){let t=o.draft,n=()=>t===o.draft&&o.state.activeView==="indoor",e=()=>{n()&&o.render(o.state)};return{drawerMode:!0,workingSpace:l,activeTab:o.draft.activeStudioTab,aiRemodelBusy:!!t.previewBusy,aiRemodelNotice:t.preview&&{...t.preview,stale:t.preview.revision!==t.draftRevision||t.conflict},aiPrompt:t.prompt,onPromptInput:i=>{t.prompt=i},onApplyPreview:()=>{let i=t.preview;!n()||!i||i.revision!==t.draftRevision||t.conflict||t.stageApplyAiRemodelDraft(a,i.layout)&&(t.preview=null,e())},onCloseDrawer:()=>o.callbacks.onToggleIndoorStudio?.(!1),onChangeTab:i=>{o.draft.activeStudioTab=i,e()},onSelectStudioRoom:(i,c)=>o.callbacks.onSwitchFloor?.(c,i),onSelectFurniture:(i,c)=>{o.draft.selectFurniture(i,c),e()},onDraftFlooring:(i,c)=>{o.draft.stageFlooring(a,i,c)&&e()},onDraftAddFurniture:(i,c)=>{o.draft.stageAddFurniture(a,i,c)&&e()},onDraftRotateFurniture:(i,c)=>{o.draft.stageRotateFurniture(a,i,c)&&e()},onDraftCycleVariant:(i,c)=>{o.draft.stageCycleFurnitureVariant(a,i,c)&&e()},onDraftRemoveFurniture:(i,c)=>{o.draft.stageRemoveFurniture(a,i,c)&&e()},onDraftSetRoomFurniture:(i,c)=>{o.draft.stageUpdateRoomFurniture(a,i,c)&&e()},onDraftRoomUpdate:(i,c)=>{o.draft.stageRoomUpdate(a,i,c)&&e()},onDraftAddRoom:(i,c)=>{let d=o.draft.stageAddRoom(a,i,c);d&&(o.callbacks.onSwitchFloor?.(i,d),e())},onDraftDeleteRoom:i=>{let c=o.draft.stageDeleteRoom(a,i);c&&(o.callbacks.onInspectRoom?.(c,l),e())},onDraftFloorAdd:i=>{let c=o.draft.stageFloorAdd(a,i);c&&(o.callbacks.onSwitchFloor?.(c,null),e())},onDraftFloorRename:(i,c)=>{o.draft.stageFloorRename(a,i,c)&&e()},onDraftFloorDelete:i=>{let c=o.draft.stageFloorDelete(a,i);c&&(o.callbacks.onSwitchFloor?.(c,null),e())},onDraftFloorReorder:(i,c)=>{o.draft.stageFloorReorder(a,i,c)&&e()},onDraftMoveRoomFloor:(i,c)=>{o.draft.stageMoveRoomFloor(a,i,c)&&(o.callbacks.onSwitchFloor?.(c,i),e())},onDraftMobileBase:i=>{o.draft.stageMobileBase(a,i)&&e()},onAiRemodelRequest:async(i,c)=>{if(!n()||t.previewBusy||!o.callbacks.onAiRemodelIndoor)return;let d=t.draftRevision,s=(t.previewRequest||0)+1;t.previewRequest=s,t.previewBusy=!0,t.preview=null,e();try{let r=await o.callbacks.onAiRemodelIndoor(i,c);if(!n()||s!==t.previewRequest||t.spaceId!==c)return;if(!r?.ok||!r.preview_only||!r.draft_space)throw new Error(r?.message||"\u672A\u80FD\u751F\u6210\u6539\u9020\u9884\u89C8\uFF0C\u8BF7\u91CD\u8BD5\u3002");t.preview={id:s,revision:d,layout:r.draft_space,summary:r.summary,changes:r.changes||[]}}catch(r){n()&&o.callbacks.onToast?.(r.message||"\u6539\u9020\u9884\u89C8\u5931\u8D25","risk")}finally{t.previewRequest===s&&(t.previewBusy=!1),e()}}}}export{M as a,D as b,R as c,I as d,q as e,S as f};
