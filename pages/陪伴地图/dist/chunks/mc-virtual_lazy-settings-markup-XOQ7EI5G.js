import{a as t}from"./chunk-LKEKHXIS.js?v=1.3.2";var n={};t(n,{SETTINGS_MODAL_MARKUP:()=>e});var e=`    <div class="mc-modal-backdrop" id="modal-settings" role="dialog" aria-modal="true" aria-labelledby="settings-title">
      <div class="mc-modal mc-modal-card mc-modal-wide">
        <div class="mc-modal-head mc-modal-header">
          <h2 id="settings-title">\u2699\uFE0F \u5916\u89C2\u4E3B\u9898\u3001\u5730\u56FE\u6A21\u5F0F\u4E0E\u4E2A\u6027\u8BBE\u7F6E</h2>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-settings" aria-label="\u5173\u95ED">\u2715</button>
        </div>
        <form id="settings-form">
          <div class="mc-hint mc-settings-notice" id="settings-write-status" role="status"></div>
          <div class="mc-modal-body">
            <div id="mc-v340-launcher-bar" class="mc-v340-launcher-bar">
              <button type="button" class="mc-v340-launcher-btn" id="btn-open-perf-tuner">
                <strong>\u26A1 \u6027\u80FD\u8C03\u4F18 &amp; FPS \u6D6E\u7A97</strong>
                <span>\u786C\u4EF6\u4F53\u68C0 \xB7 \u4E94\u6863\u753B\u8D28\u9884\u8BBE\uFF08\u81EA\u52A8 / \u5E73\u8861 / \u7ACB\u4F53\u5EFA\u7B51 / \u6E05\u6670\u5EA6\u4E0E\u6E32\u67D3\u6863\u4F4D\uFF09\xB7 14 \u9879\u5373\u65F6\u751F\u6548</span>
              </button>
              <button type="button" class="mc-v340-launcher-btn" id="btn-open-expansion-hub">
                <strong>\u{1F9E9} \u62D3\u5C55\u5305\u4E2D\u5FC3</strong>
                <span>\u53EF\u9009\u79BB\u7EBF\u5730\u56FE\u4E0E\u8DEF\u7F51\u62D3\u5C55\u5305 \xB7 \u65AD\u70B9\u7EED\u4F20 &amp; \u79BB\u7EBF\u5BFC\u5165</span>
              </button>
            </div>
            <!-- \u{1F326}\uFE0F \u5929\u6C14\u540C\u6B65\u4E0E\u5B9E\u51B5\u8BCA\u65AD\uFF08\u966A\u4F34\u5C0F\u5C4B \u2194 \u5730\u56FE \xB7 \u4E00\u773C\u53EF\u89C1\u6781\u7B80\u5165\u53E3\uFF09 -->
            <div class="mc-fuse-card" id="settings-weather-sync-section">
              <div class="mc-fuse-head">
                <span>\u{1F326}\uFE0F \u5929\u6C14\u540C\u6B65\u4E0E\u5B9E\u51B5\u8BCA\u65AD\uFF08\u966A\u4F34\u5C0F\u5C4B \u2194 \u5730\u56FE\uFF09</span>
                <span class="mc-badge" id="settings-weather-sync-badge">\u68C0\u6D4B\u4E2D\u2026</span>
              </div>
              <div class="mc-weather-sync-summary" id="settings-weather-sync-summary">\u6B63\u5728\u8BFB\u53D6\u5730\u56FE\u5F53\u524D\u5B9E\u51B5\u4E0E\u966A\u4F34\u5C0F\u5C4B\u5929\u6C14\u5FEB\u7167\u2026</div>
              <div class="mc-weather-sync-diag" id="settings-weather-sync-diagnosis" role="status"></div>
              <div class="mc-field">
                <label class="mc-label" for="settings-weather-sync-mode">\u5929\u6C14\u540C\u6B65\u7B56\u7565\uFF08\u968F\u65F6\u5207\u6362\uFF0C\u65E0\u9700\u914D\u7F6E\u5BC6\u94A5\uFF09</label>
                <select class="mc-select" id="settings-weather-sync-mode">
                  <option value="auto_match">\u81EA\u52A8\u5339\u914D\uFF08\u63A8\u8350 \xB7 \u540C\u57CE\u590D\u7528\u966A\u4F34\u5C0F\u5C4B\u5929\u6C14\uFF0C\u5F02\u5730\u81EA\u52A8\u62C9\u53D6\u5F53\u5730\u514D\u8D39\u5B9E\u51B5\uFF09</option>
                  <option value="follow_companion">\u59CB\u7EC8\u8DDF\u968F\u966A\u4F34\u5C0F\u5C4B\u5929\u6C14\uFF08\u65E0\u89C6\u57CE\u5E02\u540D\u5DEE\u5F02\uFF0C\u5B8C\u5168\u4E0E\u966A\u4F34\u804A\u5929\u5929\u6C14\u4FDD\u6301\u4E00\u81F4\uFF09</option>
                  <option value="open_meteo_only">\u72EC\u7ACB\u514D\u8D39\u5B9E\u51B5\u5929\u6C14\uFF08\u59CB\u7EC8\u6309\u5730\u56FE\u5750\u6807\u62C9\u53D6 Open-Meteo \u516C\u5F00\u5B9E\u51B5\uFF0C\u514D\u9AD8\u5FB7\u5BC6\u94A5\uFF09</option>
                </select>
              </div>
              <div class="mc-action-row mc-weather-sync-actions">
                <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-sync-weather-now">\u{1F504} \u7ACB\u5373\u540C\u6B65\u5E76\u6D4B\u8BD5\u5929\u6C14</button>
                <button type="button" class="mc-btn mc-btn-sm" id="btn-weather-follow-companion" hidden>\u2728 \u4E00\u952E\u8DDF\u968F\u966A\u4F34\u5929\u6C14</button>
                <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-weather-open-cottage">\u{1F3E1} \u524D\u5F80\u966A\u4F34\u5C0F\u5C4B\u8C03\u5929\u6C14 \u2192</button>
              </div>
              <details class="mc-auth-guide-details mc-weather-guide-details" id="settings-weather-sync-guide">
                <summary class="mc-auth-guide-summary">\u{1F4D6} \u5929\u6C14\u5728\u54EA\u91CC\u8C03\uFF1F\u4E3A\u4EC0\u4E48\u6709\u65F6\u6CA1\u540C\u6B65\u8FC7\u6765\uFF1F\uFF083 \u6B65\u6392\u67E5\uFF09</summary>
                <ol class="mc-auth-guide-steps">
                  <li><strong>\u966A\u4F34\u5C0F\u5C4B\u4FA7</strong>\uFF1A\u5728\u966A\u4F34\u5C0F\u5C4B\u300C\u611F\u77E5 \u2192 \u5929\u6C14\u300D\u8BBE\u7F6E\u5929\u6C14\u6E90\uFF08\u548C\u98CE / \u9AD8\u5FB7 / \u514D\u8D39 Open-Meteo\uFF09\uFF0C\u5E76\u5728\u300C\u884C\u52A8 \u2192 \u5916\u90E8\u63D2\u4EF6\u6388\u6743 \u2192 \u966A\u4F34\u5730\u56FE\u300D\u5F00\u542F <code>role_context.read</code>\uFF08\u8BFB\u53D6\u4E0A\u4E0B\u6587\uFF09\u3002</li>
                  <li><strong>\u57CE\u5E02\u4E0D\u4E00\u81F4\u4E5F\u80FD\u540C\u6B65</strong>\uFF1A\u82E5\u5730\u56FE\u89D2\u8272\u6B63\u5728\u5916\u5730\u65C5\u884C\u3001\u6216\u4E24\u8FB9\u7684\u57CE\u5E02\u5199\u6CD5\u4E0D\u540C\uFF08\u5982 <code>\u6D59\u6C5F\u7701\u676D\u5DDE\u5E02\u897F\u6E56\u533A</code> \u4E0E <code>\u676D\u5DDE</code>\uFF09\uFF0C\u4E0A\u65B9\u5DF2\u81EA\u52A8\u8BC6\u522B\u5E38\u89C1\u7701\u5E02\u533A\uFF1B\u82E5\u4F60\u5E0C\u671B\u65E0\u89C6\u57CE\u5E02\u5DEE\u5F02\uFF0C\u76F4\u63A5\u9009 <strong>\u300C\u59CB\u7EC8\u8DDF\u968F\u966A\u4F34\u5C0F\u5C4B\u5929\u6C14\u300D</strong> \u6216\u70B9 <strong>\u300C\u4E00\u952E\u8DDF\u968F\u966A\u4F34\u5929\u6C14\u300D</strong>\u3002</li>
                  <li><strong>\u514D\u5BC6\u94A5\u515C\u5E95</strong>\uFF1A\u5373\u4F7F\u672A\u586B\u5199\u9AD8\u5FB7\u6216\u548C\u98CE\u5BC6\u94A5\uFF0C\u966A\u4F34\u5730\u56FE\u4E5F\u4F1A\u81EA\u52A8\u4ECE\u514D\u8D39\u7684 <strong>Open-Meteo</strong> \u516C\u5F00\u6E90\u83B7\u53D6\u5B9E\u65F6\u6E29\u5EA6\u4E0E\u5929\u6C14\uFF0C\u5E76\u56DE\u5199\u7ED3\u6784\u5316\u5B9E\u51B5\u7ED9\u966A\u4F34\u4E3B\u63D2\u4EF6\u3002</li>
                </ol>
              </details>
            </div>
            <div class="mc-field">
              <span class="mc-label">6 \u5957\u5B98\u65B9\u4E3B\u9898\uFF08\u4E0E\u966A\u4F34\u5C0F\u5C4B\u5B8C\u5168\u540C\u6E90\uFF0C\u5B9E\u65F6\u540C\u6B65 3D \u5730\u56FE\u3001\u5BA4\u5185\u7A7A\u95F4\u4E0E\u573A\u666F\u821E\u53F0\uFF09</span>
              <div class="mc-theme-grid" id="settings-theme-grid">
                <button type="button" class="mc-theme-swatch is-active" data-theme="dawn" data-pick-theme="dawn">
                  <div class="mc-theme-swatch-head"><strong>\u6668\u96FE</strong><span class="mc-theme-mode-tag">\u6D45\u8272</span></div>
                  <span class="mc-hint" style="color: var(--mc-text-soft);">\u6D45\u6696\u7C73\u767D \xB7 \u6728\u8272\u7EB8\u7EB9</span>
                  <div class="mc-theme-dots">
                    <span class="mc-theme-dot" style="background: var(--mc-canvas);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-accent);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-window-glow);"></span>
                  </div>
                </button>
                <button type="button" class="mc-theme-swatch" data-theme="courtyard" data-pick-theme="courtyard">
                  <div class="mc-theme-swatch-head"><strong>\u5EAD\u9662</strong><span class="mc-theme-mode-tag">\u6D45\u8272</span></div>
                  <span class="mc-hint" style="color: var(--mc-text-soft);">\u6E05\u723D\u8349\u7EFF \xB7 \u65E5\u95F4\u5929\u5149</span>
                  <div class="mc-theme-dots">
                    <span class="mc-theme-dot" style="background: var(--mc-canvas);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-accent);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-ok);"></span>
                  </div>
                </button>
                <button type="button" class="mc-theme-swatch" data-theme="dusk" data-pick-theme="dusk">
                  <div class="mc-theme-swatch-head"><strong>\u66AE\u8272</strong><span class="mc-theme-mode-tag">\u6D45\u8272</span></div>
                  <span class="mc-hint" style="color: var(--mc-text-soft);">\u7425\u73C0\u9676\u571F \xB7 \u508D\u665A\u4F59\u6656</span>
                  <div class="mc-theme-dots">
                    <span class="mc-theme-dot" style="background: var(--mc-canvas);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-accent);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-window-glow);"></span>
                  </div>
                </button>
                <button type="button" class="mc-theme-swatch" data-theme="night" data-pick-theme="night">
                  <div class="mc-theme-swatch-head"><strong>\u591C\u8BFB</strong><span class="mc-theme-mode-tag">\u6DF1\u8272</span></div>
                  <span class="mc-hint" style="color: var(--mc-text-soft);">\u4F4E\u7167\u975B\u84DD \xB7 \u6708\u767D\u58A8\u97F5</span>
                  <div class="mc-theme-dots">
                    <span class="mc-theme-dot" style="background: var(--mc-canvas);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-accent);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-window-glow);"></span>
                  </div>
                </button>
                <button type="button" class="mc-theme-swatch" data-theme="walnut" data-pick-theme="walnut">
                  <div class="mc-theme-swatch-head"><strong>\u6DF1\u6797</strong><span class="mc-theme-mode-tag">\u6DF1\u8272</span></div>
                  <span class="mc-hint" style="color: var(--mc-text-soft);">\u80E1\u6843\u6728\u4F5C \xB7 \u82D4\u7EFF\u6C89\u7A33</span>
                  <div class="mc-theme-dots">
                    <span class="mc-theme-dot" style="background: var(--mc-canvas);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-accent);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-ok);"></span>
                  </div>
                </button>
                <button type="button" class="mc-theme-swatch" data-theme="contrast" data-pick-theme="contrast">
                  <div class="mc-theme-swatch-head"><strong>\u9AD8\u5BF9\u6BD4</strong><span class="mc-theme-mode-tag">\u6E05\u6670</span></div>
                  <span class="mc-hint" style="color: var(--mc-text-soft);">\u7EAF\u767D\u53CD\u5DEE \xB7 \u5F3A\u7126\u70B9\u73AF</span>
                  <div class="mc-theme-dots">
                    <span class="mc-theme-dot" style="background: var(--mc-canvas);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-accent);"></span>
                    <span class="mc-theme-dot" style="background: var(--mc-text-strong);"></span>
                  </div>
                </button>
              </div>
              <label style="display: flex; align-items: center; gap: 8px; margin-top: 8px; cursor: pointer;">
                <input type="checkbox" id="settings-auto-follow-cottage" />
                <span class="mc-label">\u8DDF\u968F\u966A\u4F34\u5C0F\u5C4B\u4E3B\u9898\uFF08\u81EA\u52A8\u7EE7\u627F\u966A\u4F34\u4E3B\u63D2\u4EF6\u5F53\u524D\u5916\u89C2\uFF0C\u5207\u6362\u5C0F\u5C4B\u4E3B\u9898\u65F6\u5B9E\u65F6\u540C\u6B65\uFF09</span>
              </label>
            </div>

            <div class="mc-grid-2">
              <div class="mc-field">
                <label class="mc-label" for="settings-engine-tier">\u771F\u5B9E\u5730\u7403\u5730\u56FE\u6A21\u5F0F</label>
                <select class="mc-select" id="settings-engine-tier">
                  <option value="auto">\u81EA\u52A8\u4F18\u9009\uFF08\u63A8\u8350\uFF09</option>
                  <option value="tier1_maplibre">\u514D\u8D39 3D \u5730\u56FE\u4E0E\u536B\u661F\u5730\u7403\uFF08\u514D\u5BC6\u94A5\xB7\u63A8\u8350\uFF09</option>
                  <option value="tier2_china_direct">\u56FD\u5185\u76F4\u8FDE\u5730\u56FE\uFF08\u9AD8\u5FB7 / \u5929\u5730\u56FE\uFF0C\u514D\u4EE3\u7406\uFF09</option>
                  <option value="tier3_cesium_google">\u8C37\u6B4C\u7167\u7247\u7EA7\u5B9E\u666F 3D\uFF08\u9700\u586B\u5BC6\u94A5\uFF09</option>
                  <option value="tier0_offline">\u79BB\u7EBF\u8F7B\u91CF\u624B\u7ED8\u5730\u7403\uFF08\u65AD\u7F51\u53EF\u7528\uFF09</option>
                </select>
              </div>
              <div class="mc-field">
                <label class="mc-label" for="settings-realism">\u901A\u52E4\u62DF\u771F\u5EA6\u6863\u4F4D</label>
                <select class="mc-select" id="settings-realism">
                  <option value="1">1 \xB7 \u610F\u5883\u8F7B\u4EAB\u6863\uFF08\u9ED8\u8BA4\u63A8\u8350\uFF09</option>
                  <option value="2">2 \xB7 \u6807\u51C6\u751F\u6D3B\u6863</option>
                  <option value="3">3 \xB7 \u786C\u6838\u62DF\u771F\u6863</option>
                </select>
              </div>
            </div>

            <!-- \u79BB\u7EBF\u5730\u56FE\u5305\u7BA1\u7406\uFF08\u81EA\u7136\u5730\u7403\u5E95\u56FE + \u5168\u7403/\u57CE\u5E02\u79BB\u7EBF\u5305 + \u672C\u5730 .pmtiles / .mbtiles \u6302\u8F7D\uFF09 -->
            <div class="mc-fuse-card" id="settings-offline-packs-section"></div>

            <div class="mc-grid-2">
              <div class="mc-field">
                <label class="mc-label" for="settings-default-map-style">\u9ED8\u8BA4\u6253\u5F00\u7684\u5730\u56FE\u6837\u5F0F</label>
                <select class="mc-select" id="settings-default-map-style">
                  <option value="3d_buildings">\u{1F3DB}\uFE0F 3D \u5EFA\u7B51\uFF08\u9ED8\u8BA4\u63A8\u8350\uFF09</option>
                  <option value="satellite">\u{1F6F0}\uFE0F \u536B\u661F\u5730\u7403\uFF08\u9AD8\u6E05\u771F\u5B9E\u5F71\u50CF\uFF09</option>
                  <option value="night">\u{1F319} \u5B9E\u666F\u591C\u666F\uFF08NASA \u9ED1\u5927\u7406\u77F3 + \u6DF1\u8272\u8857\u666F\uFF09</option>
                  <option value="vector">\u{1F33F} \u77E2\u91CF\u624B\u7ED8\uFF08\u63D2\u753B\u77E2\u91CF\u4E0E\u81EA\u5B9A\u4E49\u5730\u56FE\uFF09</option>
                </select>
              </div>
              <div class="mc-field">
                <label class="mc-label" for="settings-world-familiarity">\u4E16\u754C\u719F\u77E5\u5EA6\u4E0E\u9632\u5267\u900F\u8FF7\u96FE</label>
                <select class="mc-select" id="settings-world-familiarity">
                  <option value="all_known">\u5168\u90E8\u719F\u77E5\uFF08\u5168\u56FE\u660E\u6717\uFF0C\u4F19\u4F34\u719F\u6089\u6574\u7247\u533A\u57DF\uFF09</option>
                  <option value="mostly_known">\u5927\u81F4\u719F\u77E5 \xB7 \u9ED8\u8BA4\uFF08\u719F\u6089\u5E38\u53BB\u4E4B\u5730\uFF0C\u8FDC\u5904\u8F7B\u96FE\u7559\u767D\uFF09</option>
                  <option value="fog_explore">\u672A\u77E5\u63A2\u7D22\uFF08\u5230\u7AD9\u81EA\u52A8\u70B9\u4EAE\uFF0C\u804A\u5929\u4E25\u9632\u5267\u900F\u672A\u8BBF\u4E4B\u5904\uFF09</option>
                </select>
              </div>
            </div>

            <div class="mc-grid-2">
              <div class="mc-field">
                <label class="mc-label" for="settings-route-line-mode">\u8DEF\u7EBF\u8FDE\u7EBF\u6837\u5F0F\uFF083D \u5149\u5F27\u9632\u906E\u6321\uFF09</label>
                <select class="mc-select" id="settings-route-line-mode">
                  <option value="arc_3d">\u2728 3D \u51CC\u7A7A\u5149\u5F27\uFF08\u9ED8\u8BA4 \xB7 \u629B\u7269\u7EBF\u98DE\u8D8A 3D \u5EFA\u7B51\u5C4B\u9876\uFF09</option>
                  <option value="ground_xray">\u{1F6E3}\uFE0F \u8D34\u5730\u900F\u89C6\u8DEF\u7EBF\uFF08\u67D4\u548C\u534A\u900F\u660E 3D \u5EFA\u7B51\u900F\u89C6\u8857\u9053\uFF09</option>
                  <option value="hover_only">\u{1FA84} \u6781\u7B80\u7EAF\u51C0\xB7\u60AC\u505C\u5347\u5F27\uFF08\u5E73\u65F6\u9690\u53BB\uFF0C\u60AC\u505C\u8DEF\u7EBF\u4E1D\u6ED1\u5347\u5F27\uFF09</option>
                  <option value="nav_on_demand">\u{1F9ED} \u4EC5\u5BFC\u822A\u4E0E\u60AC\u505C\u663E\u793A\uFF08\u901A\u52E4\u9014\u4E2D\u6216\u60AC\u505C\u9009\u4E2D\u5730\u6807\u65F6\u663E\u793A\u8DEF\u7EBF\uFF09</option>
                </select>
              </div>
              <div class="mc-field">
                <label class="mc-label" for="btn-replay-onboarding-tour">\u4EA4\u4E92\u5F0F\u65B0\u624B\u5F15\u5BFC</label>
                <button type="button" class="mc-btn mc-btn-sm" id="btn-replay-onboarding-tour" style="justify-content: center;">
                  \u2728 \u91CD\u65B0\u64AD\u653E\u65B0\u624B\u5F15\u5BFC\uFF086 \u6B65\u5BFC\u89C8\uFF09
                </button>
              </div>
            </div>

            <!-- \u5DE6\u4E0A\u89D2\u63D2\u4EF6\u56FE\u6807\u81EA\u5B9A\u4E49 -->
            <div class="mc-fuse-card" id="settings-brand-icon-section">
              <div class="mc-fuse-head">
                <span>\u{1F3F7}\uFE0F \u5DE6\u4E0A\u89D2\u63D2\u4EF6\u56FE\u6807</span>
                <span class="mc-badge" id="settings-brand-icon-badge">\u5185\u7F6E\u9ED8\u8BA4\u56FE\u6807</span>
              </div>
              <div class="mc-avatar-settings-row">
                <div class="mc-settings-brand-preview" id="settings-brand-icon-preview" aria-label="\u63D2\u4EF6\u56FE\u6807\u9884\u89C8">
                  <img id="settings-brand-icon-img" src="./assets/plugin-icon.png" alt="\u63D2\u4EF6\u56FE\u6807\u9884\u89C8" />
                </div>
                <div class="mc-avatar-settings-controls">
                  <div class="mc-action-row" style="margin-top: 0;">
                    <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-upload-brand-icon">\u{1F4E4} \u4E0A\u4F20\u81EA\u5B9A\u4E49\u56FE\u6807</button>
                    <button type="button" class="mc-btn mc-btn-sm" id="btn-reset-brand-icon">\u21A9 \u6062\u590D\u9ED8\u8BA4\u56FE\u6807</button>
                    <input type="file" id="settings-brand-icon-file" accept="image/png,image/jpeg,image/webp" hidden />
                  </div>
                  <div class="mc-hint" id="settings-brand-icon-status" style="margin-top: 6px;">
                    \u652F\u6301 PNG / JPEG / WebP\uFF08\u2264 5 MB\uFF09\uFF0C\u70B9\u51FB\u5DE6\u4E0A\u89D2\u56FE\u6807\u4EA6\u53EF\u76F4\u8FBE\u66F4\u6362\uFF1B\u652F\u6301\u672C\u5730\u9996\u5E27\u65E0\u95EA\u70C1\u7F13\u5B58\u3002
                  </div>
                </div>
              </div>
            </div>

            <!-- \u89D2\u8272\u5934\u50CF\u8BBE\u7F6E\uFF08\u81EA\u52A8\u540C\u6B65\u966A\u4F34\u5C0F\u5C4B\u300C\u81EA\u6211\u300D\u89D2\u8272\u6863\u6848\u5934\u50CF / \u81EA\u5B9A\u4E49\u4E0A\u4F20\u6216\u94FE\u63A5\uFF09 -->
            <div class="mc-fuse-card" id="settings-avatar-section">
              <div class="mc-fuse-head">
                <span>\u{1F3A8} \u89D2\u8272\u5934\u50CF\uFF08\u4F18\u5148\u540C\u6B65\u966A\u4F34\u5C0F\u5C4B\u89D2\u8272\u6863\u6848\uFF09</span>
                <span class="mc-badge" id="settings-avatar-badge">\u9996\u5B57\u5FBD\u7AE0</span>
              </div>
              <div class="mc-avatar-settings-row">
                <div class="mc-settings-avatar-preview" id="settings-avatar-preview" aria-label="\u4F19\u4F34\u5934\u50CF\u9884\u89C8">\u4F34</div>
                <div class="mc-avatar-settings-controls">
                  <div class="mc-field" style="margin-bottom: 6px;">
                    <label class="mc-label" for="settings-avatar-mode">\u5934\u50CF\u6765\u6E90\u6A21\u5F0F\uFF08\u6240\u6709\u89D2\u8272\u5171\u7528\uFF09</label>
                    <select class="mc-select" id="settings-avatar-mode">
                      <option value="auto_sync">\u81EA\u52A8\u540C\u6B65\u966A\u4F34\u63D2\u4EF6\u89D2\u8272\u5934\u50CF\uFF08\u63A8\u8350\uFF09</option>
                      <option value="custom">\u4F7F\u7528\u81EA\u5B9A\u4E49\u5934\u50CF\uFF08\u672C\u5730\u4E0A\u4F20 / \u94FE\u63A5\uFF09</option>
                    </select>
                  </div>
                  <div class="mc-action-row" style="margin-top: 0;">
                    <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-sync-avatar">\u{1F504} \u540C\u6B65\u6210\u529F\u540E\u5207\u4E3A\u81EA\u52A8</button>
                    <button type="button" class="mc-btn mc-btn-sm" id="btn-upload-avatar">\u{1F4E4} \u4E0A\u4F20\u672C\u5730\u56FE\u7247</button>
                    <input type="file" id="settings-avatar-file" accept="image/png,image/jpeg,image/webp" hidden />
                  </div>
                </div>
              </div>
              <div class="mc-field" style="margin-top: 4px;">
                <label class="mc-label" for="settings-avatar-url">\u81EA\u5B9A\u4E49\u5934\u50CF\u94FE\u63A5\uFF08\u81EA\u5B9A\u4E49\u6A21\u5F0F\u53EF\u9009\uFF0C\u7559\u7A7A\u4F18\u5148\u4F7F\u7528\u672C\u5730\u4E0A\u4F20\uFF09</label>
                <input type="url" class="mc-input" id="settings-avatar-url" placeholder="https://example.com/avatar.png\uFF08\u652F\u6301 PNG / JPEG / WebP\uFF0C\u4E0A\u9650 5 MB\uFF09" />
              </div>
              <div class="mc-hint" id="settings-avatar-status">
                \u4F18\u5148\u81EA\u52A8\u540C\u6B65\u966A\u4F34\u5C0F\u5C4B\u300C\u81EA\u6211 \u2192 \u89D2\u8272\u6863\u6848\u300D\u771F\u5B9E\u5934\u50CF\uFF0C\u5E76\u5168\u7AD9\u7EDF\u4E00\u5448\u73B0\u4E8E\u5730\u56FE\u56FE\u9489\u3001\u5BA4\u5185\u7A7A\u95F4\u3001\u624B\u7ED8\u5730\u56FE\u4E0E\u573A\u666F\u821E\u53F0\u3002
              </div>
            </div>

            <!-- \u7528\u6237\u5934\u50CF\u8BBE\u7F6E\uFF08\u300C\u4F60\u300D\xB7 3D \u5730\u56FE\u56FE\u9489 & \u5BA4\u5185\u5E76\u80A9\u966A\u4F34\u7EDF\u4E00\u5C55\u793A\uFF09 -->
            <div class="mc-fuse-card" id="settings-user-avatar-section">
              <div class="mc-fuse-head">
                <span>\u{1F464} \u7528\u6237\u5934\u50CF\u8BBE\u7F6E\uFF08\u300C\u4F60\u300D\uFF09</span>
                <span class="mc-badge mc-badge-ok" id="settings-user-avatar-badge">\u81EA\u52A8\u540C\u6B65 QQ \u5934\u50CF</span>
              </div>
              <div class="mc-avatar-settings-row">
                <div class="mc-settings-avatar-preview" id="settings-user-avatar-preview" aria-label="\u6211\u7684\u5934\u50CF\u9884\u89C8">\u4F60</div>
                <div class="mc-avatar-settings-controls">
                  <div class="mc-field" style="margin-bottom: 6px;">
                    <label class="mc-label" for="settings-user-avatar-mode">\u6211\u7684\u5934\u50CF\u663E\u793A\u65B9\u5F0F\uFF08\u6240\u6709\u89D2\u8272\u5171\u7528\uFF09</label>
                    <select class="mc-select" id="settings-user-avatar-mode">
                      <option value="auto_qq">\u81EA\u52A8\u540C\u6B65 QQ \u5934\u50CF\uFF08\u9ED8\u8BA4\u63A8\u8350\uFF09</option>
                      <option value="custom">\u4E0A\u4F20\u81EA\u5B9A\u4E49\u5934\u50CF</option>
                      <option value="initials">\u6587\u5B57\u5FBD\u6807\u300C\u4F60\u300D</option>
                    </select>
                  </div>
                  <div class="mc-action-row" style="margin-top: 0;">
                    <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-upload-user-avatar">\u{1F4E4} \u4E0A\u4F20\u81EA\u5B9A\u4E49\u5934\u50CF</button>
                    <button type="button" class="mc-btn mc-btn-sm" id="btn-refresh-user-avatar">\u{1F504} \u5237\u65B0\u540C\u6B65</button>
                    <input type="file" id="settings-user-avatar-file" accept="image/png,image/jpeg,image/webp" hidden />
                  </div>
                </div>
              </div>
              <div class="mc-hint" id="settings-user-avatar-status">
                \u9ED8\u8BA4\u81EA\u52A8\u540C\u6B65\u4F60\u7684 QQ \u5934\u50CF\uFF0C\u7EDF\u4E00\u5448\u73B0\u5728 3D \u5730\u56FE\u5B9A\u4F4D\u4E0E\u5BA4\u5185\u5E76\u80A9\u966A\u4F34\u4E2D\uFF1B\u4E0D\u53EF\u7528\u65F6\u81EA\u52A8\u4F18\u96C5\u56DE\u9000\u4E3A\u300C\u4F60\u300D\u6587\u5B57\u5FBD\u6807\u3002
              </div>
            </div>

            <!-- \u7CFB\u7EDF\u4EE3\u7406\u5730\u5740\u4E0E\u56FD\u5185\u76F4\u8FDE\u767D\u540D\u5355 -->
            <div class="mc-fuse-card" id="settings-proxy-section">
              <div class="mc-fuse-head">
                <span>\u{1F310} \u7CFB\u7EDF\u4EE3\u7406\u5730\u5740\u4E0E\u56FD\u5185\u76F4\u8FDE\u767D\u540D\u5355</span>
                <span class="mc-badge" id="settings-proxy-badge">\u81EA\u52A8\u68C0\u6D4B</span>
              </div>
              <div class="mc-field">
                <label class="mc-label" for="settings-proxy-url">\u7CFB\u7EDF\u4EE3\u7406\u5730\u5740\uFF08\u6D77\u5916 3D \u5730\u7403\u3001\u536B\u661F\u56FE\u4E0E\u5B9E\u65F6\u5929\u6C14\u52A0\u901F\uFF09</label>
                <label class="mc-label" id="settings-clear-proxy-wrap" hidden>
                  <input type="checkbox" id="settings-clear-proxy" /> \u6E05\u9664\u5DF2\u4FDD\u5B58\u7684\u4EE3\u7406\u5730\u5740
                </label>
                <input type="text" class="mc-input" id="settings-proxy-url" placeholder="\u4F8B\u5982 http://127.0.0.1:7890 \u6216 socks5://127.0.0.1:10808\uFF08\u7559\u7A7A\u4FDD\u7559\u5DF2\u4FDD\u5B58\u7684\u5730\u5740\uFF09" autocomplete="off" />
              </div>
              <div class="mc-field">
                <label class="mc-label" for="settings-proxy-bypass">\u4EE3\u7406\u76F4\u8FDE\u767D\u540D\u5355\uFF08\u9017\u53F7\u5206\u9694\uFF0C\u56FD\u5185\u4E0E\u672C\u673A\u57DF\u540D\u81EA\u52A8\u76F4\u8FDE\uFF09</label>
                <input type="text" class="mc-input" id="settings-proxy-bypass" placeholder="localhost, 127.0.0.1, ::1, .amap.com, restapi.amap.com" autocomplete="off" />
              </div>
              <div class="mc-action-row" style="margin-top: 2px;">
                <button type="button" class="mc-btn mc-btn-sm" id="btn-test-proxy">\u{1F9EA} \u6D4B\u8BD5\u4EE3\u7406\u8FDE\u901A\u6027</button>
                <span class="mc-hint" id="settings-proxy-status">\u652F\u6301 http://\u3001https://\u3001socks5://\u3001socks5h:// \u6216\u7559\u7A7A\u81EA\u52A8\u68C0\u6D4B\u3002</span>
              </div>
            </div>

            <!-- \u8C37\u6B4C\u7167\u7247\u7EA7\u5B9E\u666F 3D \u6708\u5EA6\u5B89\u5168\u7194\u65AD\u4EEA -->
            <div class="mc-fuse-card">
              <div class="mc-fuse-head">
                <span>\u{1F6E1}\uFE0F \u8C37\u6B4C\u7167\u7247\u7EA7\u5B9E\u666F 3D \u6708\u5EA6\u5B89\u5168\u7194\u65AD\u4EEA</span>
                <span class="mc-badge mc-badge-ok" id="settings-fuse-badge">0 / 800 \u4F1A\u8BDD</span>
              </div>
              <div class="mc-fuse-bar">
                <div class="mc-fuse-fill" id="settings-fuse-fill" style="width: 0%;"></div>
              </div>
              <div class="mc-hint" id="settings-fuse-note">
                \u6BCF\u6B21\u4F1A\u8BDD\u590D\u7528 3 \u5C0F\u65F6\uFF0C\u4E25\u683C\u4FDD\u7559 200 \u6B21\u514D\u8D39\u7F13\u51B2\uFF1B\u89E6\u9876\u81EA\u52A8\u5207\u56DE\u514D\u8D39 3D \u5730\u56FE\uFF0C\u7EDD\u4E0D\u4EA7\u751F\u610F\u5916\u8D26\u5355\u3002
              </div>
              <div class="mc-action-row" style="margin-top: 2px;">
                <button type="button" class="mc-btn mc-btn-sm" id="btn-test-google3d">\u6D4B\u8BD5\u5F00\u542F\u5B9E\u666F 3D \u4F1A\u8BDD</button>
              </div>
            </div>

            <div class="mc-amap-proxy-note" id="settings-amap-proxy-note" hidden>
              \u2705 \u5DF2\u5B89\u5168\u590D\u7528\u300C\u966A\u4F34\u5C0F\u5C4B \u2192 \u73B0\u5B9E\u89E6\u53CA\u300D\u670D\u52A1\u7AEF\u9AD8\u5FB7\u5730\u56FE\u670D\u52A1\uFF08\u5168\u7A0B\u96F6\u524D\u7AEF\u5BC6\u94A5\u66B4\u9732\uFF0C\u652F\u6301\u4E2D\u56FD\u5927\u9646\u5730\u5740\u68C0\u7D22\u4E0E\u8DEF\u7EBF\u89C4\u5212\uFF09\u3002
            </div>

            <!-- \u{1F9E0} \u6309\u4EFB\u52A1\u5206\u6A21\u578B\u914D\u7F6E\uFF08\u96F6\u5BC6\u94A5\u66B4\u9732\uFF0C\u81EA\u52A8\u53D1\u73B0 AstrBot Provider \u4E0E\u966A\u4F34\u4EFB\u52A1\u8DEF\u7531\uFF09 -->
            <div class="mc-fuse-card" id="settings-model-config-section">
              <div class="mc-fuse-head">
                <span>\u{1F9E0} \u6A21\u578B\u914D\u7F6E\uFF08\u6309\u4EFB\u52A1\u5206\u6D3E \xB7 \u81EA\u52A8\u8BFB\u53D6 AstrBot \u6A21\u578B\uFF09</span>
                <div style="display:flex;align-items:center;gap:6px;">
                  <span class="mc-badge" id="settings-model-config-badge">\u81EA\u52A8\u8DDF\u968F\u9ED8\u8BA4</span>
                  <button type="button" class="mc-btn mc-btn-xs" id="btn-refresh-providers" title="\u91CD\u65B0\u62C9\u53D6 AstrBot \u5F53\u524D\u53EF\u7528\u6A21\u578B\u5217\u8868">\u21BB \u5237\u65B0\u6A21\u578B</button>
                </div>
              </div>
              <div class="mc-field">
                <label class="mc-label" for="settings-llm-scene-prompt">\u573A\u666F\u63D0\u793A\u8BCD\u6DA6\u8272 / \u7FFB\u8BD1\u6A21\u578B</label>
                <select class="mc-select" id="settings-llm-scene-prompt">
                  <option value="">\u8DDF\u968F\u9ED8\u8BA4 / \u4EFB\u52A1\u8DEF\u7531</option>
                </select>
              </div>
              <div class="mc-grid-2">
                <div class="mc-field">
                  <label class="mc-label" for="settings-llm-world-gen">\u4EBA\u8BBE\u751F\u6210\u4E16\u754C / \u5BA4\u5185\u6539\u9020\u6A21\u578B</label>
                  <select class="mc-select" id="settings-llm-world-gen">
                    <option value="">\u8DDF\u968F AstrBot \u9ED8\u8BA4\u5BF9\u8BDD\u6A21\u578B</option>
                  </select>
                </div>
                <div class="mc-field">
                  <label class="mc-label" for="settings-vision-map-analyze">\u5730\u56FE AI \u8BC6\u56FE\u6807\u6CE8\u6A21\u578B</label>
                  <select class="mc-select" id="settings-vision-map-analyze">
                    <option value="">\u8DDF\u968F AstrBot \u9ED8\u8BA4\u6A21\u578B</option>
                  </select>
                </div>
              </div>
              <div class="mc-grid-2">
                <div class="mc-field">
                  <label class="mc-label" for="settings-image-backend-pref">\u573A\u666F\u751F\u56FE\u540E\u7AEF\u504F\u597D</label>
                  <select class="mc-select" id="settings-image-backend-pref">
                    <option value="auto">\u81EA\u52A8\u9009\u62E9</option>
                    <option value="private_companion">\u966A\u4F34\u63D2\u4EF6\u539F\u751F\u751F\u56FE</option>
                    <option value="openai_compatible">\u72EC\u7ACB OpenAI \u517C\u5BB9\u751F\u56FE\u63A5\u53E3</option>
                  </select>
                </div>
                <div class="mc-field">
                  <label class="mc-label" id="settings-image-model-label" for="settings-image-backend-pref">\u53EF\u7528\u751F\u56FE\u670D\u52A1</label>
                  <input type="text" class="mc-input" id="settings-image-model-custom-inline" aria-label="\u72EC\u7ACB\u7ED8\u56FE\u6A21\u578B\u540D\u79F0" placeholder="\u4F8B\u5982 gpt-image-1 \u6216\u4F60\u7684\u81EA\u5B9A\u4E49\u6A21\u578B\u540D" autocomplete="off" hidden />
                  <div class="mc-hint" id="settings-image-model-status" hidden></div>
                </div>
              </div>
              <div class="mc-field mc-companion-route-field" id="settings-companion-route-wrap">
                <div class="mc-companion-route-head">
                  <label class="mc-label" for="settings-companion-image-route">\u966A\u4F34\u751F\u56FE\u8DEF\u7EBF\u504F\u597D\uFF08\u8054\u52A8\u966A\u4F34\u4E3B\u63D2\u4EF6\u65F6\u751F\u6548\uFF09</label>
                  <span class="mc-route-status-pill" id="settings-companion-route-pill" hidden></span>
                </div>
                <select class="mc-select" id="settings-companion-image-route">
                  <option value="">\u8DDF\u968F\u966A\u4F34\u4E3B\u63D2\u4EF6\u5168\u5C40\u751F\u56FE\u961F\u5217\uFF08\u9ED8\u8BA4\uFF09</option>
                </select>
                <div class="mc-hint" id="settings-companion-route-hint">\u7559\u7A7A\u9ED8\u8BA4\u8DDF\u968F\u966A\u4F34\u4E3B\u63D2\u4EF6\u5168\u5C40\u961F\u5217\uFF1B\u4E5F\u53EF\u5355\u72EC\u6307\u5B9A NAI\u3001ComfyUI\u3001SD WebUI \u6216\u67D0\u6761\u5728\u7EBF\u751F\u56FE\u7AEF\u70B9\u3002</div>
              </div>
              <div class="mc-hint" id="settings-model-route-note">
                \u7559\u7A7A\u9879\u5C06\u81EA\u52A8\u9075\u5FAA\u966A\u4F34\u63D2\u4EF6\u4EFB\u52A1\u8DEF\u7531\u4E0E AstrBot \u9ED8\u8BA4\u6A21\u578B\uFF1B\u65E0\u9700\u91CD\u590D\u586B\u5199 API Key\u3002
              </div>
              <label style="display: flex; align-items: center; gap: 8px; cursor: pointer; margin-top: 6px;">
                <input type="checkbox" id="settings-enable-art-vision-review" checked />
                <span class="mc-label">\u542F\u7528 AI \u7ED8\u666F\u4E0E\u7CBE\u7ED8\u5E95\u56FE\u591A\u6A21\u6001\u81EA\u68C0\uFF08\u504F\u5DEE\u65F6\u81EA\u52A8\u4FEE\u6B63\u91CD\u7ED8 1 \u6B21\uFF0C\u65E0\u89C6\u89C9\u6A21\u578B\u65F6\u81EA\u52A8\u8DF3\u8FC7\uFF09</span>
              </label>
              <label style="display: flex; align-items: center; gap: 8px; cursor: pointer; margin-top: 4px;">
                <input type="checkbox" id="settings-enable-online-routing" checked />
                <span class="mc-label">\u542F\u7528\u771F\u5B9E\u8857\u9053\u4E0E\u516C\u4EA4\u8DEF\u5F84\u89C4\u5212\uFF08\u516C\u5F00\u8DEF\u7F51 / \u9AD8\u5FB7 + \u672C\u5730 30 \u5929\u7F13\u5B58\uFF0C\u8DE8\u57CE\u81EA\u52A8\u673A\u573A\u8054\u8FD0\uFF09</span>
              </label>
            </div>

            <!-- \u72EC\u7ACB AI \u7CBE\u7ED8\u5E95\u56FE\u63A5\u53E3\uFF08\u53EF\u9009\uFF0C\u7559\u7A7A\u81EA\u52A8\u590D\u7528\u966A\u4F34\u63D2\u4EF6\u4E0E\u7ED8\u56FE\u63D2\u4EF6\uFF09 -->
            <div class="mc-fuse-card" id="settings-custom-image-section">
              <div class="mc-fuse-head">
                <span>\u{1F3A8} AI \u7CBE\u7ED8\u5E95\u56FE\u72EC\u7ACB\u751F\u56FE\u63A5\u53E3\uFF08\u53EF\u9009\uFF09</span>
                <span class="mc-badge">\u7559\u7A7A\u81EA\u52A8\u590D\u7528\u5DF2\u6709\u751F\u56FE</span>
              </div>
              <div class="mc-field">
                <label class="mc-label" for="settings-custom-image-url">\u751F\u56FE\u670D\u52A1\u63A5\u53E3\u5730\u5740</label>
                <input type="url" class="mc-input" id="settings-custom-image-url" placeholder="\u4F8B\u5982 https://api.openai.com/v1\uFF08\u7559\u7A7A\u81EA\u52A8\u590D\u7528\u966A\u4F34\u63D2\u4EF6\uFF09" autocomplete="off" />
                <div class="mc-hint mc-field-inline-hint" id="settings-custom-image-url-v1-hint" hidden>\u{1F4A1} \u63D0\u793A\uFF1A\u591A\u6570 OpenAI \u517C\u5BB9\u751F\u56FE\u63A5\u53E3\u9700\u8981\u4EE5 <code>/v1</code> \u7ED3\u5C3E\uFF08\u5982 <code>https://example.com/v1</code>\uFF09\uFF0C\u82E5\u670D\u52A1\u5546\u65E0\u9700\u8DEF\u5F84\u53EF\u5FFD\u7565\u3002</div>
                <div class="mc-hint mc-field-inline-hint is-warn" id="settings-custom-image-url-change-hint" hidden>\u26A0\uFE0F \u63A5\u53E3\u5730\u5740\u5DF2\u6539\u52A8\uFF1A\u4E3A\u9632\u65E7\u5BC6\u94A5\u6CC4\u9732\u7ED9\u65B0\u57DF\u540D\uFF0C\u4FDD\u5B58\u65F6\u82E5\u672A\u586B\u5199\u65B0\u5BC6\u94A5\u5C06\u81EA\u52A8\u6E05\u7A7A\u65E7\u5BC6\u94A5\uFF08\u4E0D\u4F1A\u6E05\u7A7A\u4F60\u6B63\u5728\u8F93\u5165\u7684\u5185\u5BB9\uFF09\u3002</div>
              </div>
              <div class="mc-grid-2">
                <div class="mc-field">
                  <div class="mc-secret-label-row">
                    <label class="mc-label" for="settings-custom-image-key">\u751F\u56FE\u670D\u52A1\u5BC6\u94A5</label>
                    <span class="mc-secret-pill is-empty" id="settings-custom-image-key-pill" role="status">\u672A\u914D\u7F6E</span>
                  </div>
                  <div class="mc-secret-input-wrap">
                    <input type="password" class="mc-input" id="settings-custom-image-key" placeholder="\u672A\u914D\u7F6E\uFF1B\u7C98\u8D34 API Key \u540E\u70B9\u51FB\u4FDD\u5B58" autocomplete="new-password" />
                    <button type="button" class="mc-secret-eye-btn" id="btn-toggle-custom-image-key-vis" aria-label="\u663E\u793A\u6216\u9690\u85CF\u5F53\u524D\u8F93\u5165\u7684\u5BC6\u94A5" aria-pressed="false" title="\u4EC5\u7528\u4E8E\u6838\u5BF9\u672C\u6B21\u8F93\u5165\u7684\u8349\u7A3F\u5BC6\u94A5\uFF0C\u4FDD\u5B58\u540E\u81EA\u52A8\u9690\u85CF" hidden>\u{1F441}</button>
                  </div>
                  <label class="mc-secret-clear-wrap" id="settings-clear-custom-image-key-wrap" hidden>
                    <input type="checkbox" id="settings-clear-custom-image-key" />
                    <span>\u6E05\u9664\u5DF2\u4FDD\u5B58\u7684\u751F\u56FE\u5BC6\u94A5</span>
                  </label>
                </div>
                <div class="mc-field">
                  <label class="mc-label" for="settings-custom-image-model">\u751F\u56FE\u6A21\u578B\u540D\u79F0</label>
                  <input type="text" class="mc-input" id="settings-custom-image-model" placeholder="\u4F8B\u5982 gpt-image-1 \u6216\u4F60\u7684\u81EA\u5B9A\u4E49\u6A21\u578B\u540D" autocomplete="off" />
                </div>
              </div>
              <div class="mc-hint">\u7528\u4E8E\u5BA4\u5185\u6237\u578B\u4E0E\u624B\u7ED8\u5730\u56FE\u7684 AI \u7CBE\u7ED8\u548C\u5C40\u90E8\u8499\u7248\u6539\u56FE\uFF1B\u751F\u6210\u540E\u6C38\u4E45\u7F13\u5B58\u5728\u672C\u673A\uFF0C\u4E0D\u4F1A\u91CD\u590D\u8BA1\u8D39\u3002</div>
            </div>

            <div class="mc-grid-2">
              <div class="mc-field mc-city-suggest-field">
                <label class="mc-label" for="settings-home-city">\u4F60\u6240\u5728\u7684\u57CE\u5E02\uFF08\u8F93\u5165\u57CE\u5E02\u540D\u81EA\u52A8\u8054\u60F3\u7ECF\u7EAC\u5EA6\u4E0E\u65F6\u533A\uFF09</label>
                <input type="text" class="mc-input" id="settings-home-city" role="combobox" aria-autocomplete="list" aria-controls="settings-home-city-suggestions" aria-expanded="false" placeholder="\u641C\u7D22\u6216\u8F93\u5165\u57CE\u5E02\u540D\uFF0C\u5982 \u4E0A\u6D77 / \u676D\u5DDE / \u6210\u90FD / \u4E1C\u4EAC / \u4F26\u6566\u2026" autocomplete="off" />
                <div class="mc-city-suggest-list" id="settings-home-city-suggestions" role="listbox" aria-label="\u57CE\u5E02\u5730\u7406\u7F16\u7801\u5EFA\u8BAE" hidden></div>
                <div id="settings-home-status" class="mc-hint" role="status"></div>
                <button id="settings-home-confirm" class="mc-btn mc-btn-sm" type="button" hidden>\u786E\u8BA4\u81EA\u586B\u5750\u6807\u548C\u65F6\u533A</button>
                <div class="mc-hint" id="settings-home-city-gps-note">\u624B\u673A\u7AEF\u5B9E\u65F6\u5B9A\u4F4D\u5F00\u542F\u65F6\u4F18\u5148\u751F\u6548\uFF0C\u5E38\u9A7B\u57CE\u5E02\u4F5C\u79BB\u7EBF\u515C\u5E95\u3002</div>
              </div>
              <div class="mc-field">
                <label class="mc-label" for="settings-home-tz">\u4F60\u7684\u65F6\u533A</label>
                <input type="text" class="mc-input" id="settings-home-tz" placeholder="Asia/Shanghai" />
              </div>
            </div>

            <div class="mc-field">
              <label class="mc-label" for="settings-role-tz-mode">\u89D2\u8272\u4F5C\u606F\u65F6\u533A\u7B56\u7565</label>
              <select class="mc-select" id="settings-role-tz-mode">
                <option value="follow_user">\u540C\u9891\u966A\u4F34\uFF08\u8DDF\u968F\u6211\u7684\u65F6\u533A \xB7 \u63A8\u8350\uFF0C\u4FDD\u7559\u5F02\u5730\u98CE\u5149\u4E0E\u5929\u6C14\uFF09</option>
                <option value="role_city">\u6309\u57CE\u5E02\u771F\u5B9E\u65F6\u533A\uFF08\u663E\u793A\u4F19\u4F34\u6240\u5728\u57CE\u5E02\u7684\u771F\u5B9E\u65F6\u95F4\u4E0E\u65F6\u5DEE\uFF09</option>
              </select>
            </div>

            <div class="mc-grid-2">
              <div class="mc-field">
                <label class="mc-label" for="settings-home-lat">\u4F60\u7684\u7EAC\u5EA6</label>
                <input type="number" step="any" class="mc-input" id="settings-home-lat" min="-90" max="90" placeholder="\u9009\u62E9\u57CE\u5E02\u81EA\u52A8\u586B\u5145\u7EAC\u5EA6" />
              </div>
              <div class="mc-field">
                <label class="mc-label" for="settings-home-lng">\u4F60\u7684\u7ECF\u5EA6</label>
                <input type="number" step="any" class="mc-input" id="settings-home-lng" min="-180" max="180" placeholder="\u9009\u62E9\u57CE\u5E02\u81EA\u52A8\u586B\u5145\u7ECF\u5EA6" />
              </div>
            </div>

            <!-- \u81EA\u52A8\u7ED8\u5236\u6B64\u523B\u573A\u666F\uFF08\u9ED8\u8BA4\u5173\u95ED \xB7 \u6700\u77ED\u95F4\u9694 + \u6BCF\u65E5\u4E0A\u9650\u53CC\u91CD\u4FDD\u62A4\uFF09 -->
            <div class="mc-fuse-card" id="settings-scene-auto-art-section">
              <div class="mc-fuse-head">
                <span>\u{1F3A8} \u81EA\u52A8\u7ED8\u5236\u6B64\u523B\u573A\u666F</span>
                <span class="mc-badge">\u9ED8\u8BA4\u5173\u95ED \xB7 \u4EC5\u79C1\u804A\u751F\u6548</span>
              </div>
              <label style="display: flex; align-items: center; gap: 8px; cursor: pointer;">
                <input type="checkbox" id="settings-auto-scene-art" />
                <span class="mc-label">\u81EA\u52A8\u7ED8\u5236\u6B64\u523B\u573A\u666F\uFF08\u6253\u5F00\u6B64\u523B\u573A\u666F\u65E0\u7F13\u5B58\uFF0C\u6216\u5730\u70B9/\u623F\u95F4/\u5FC3\u5883\u5207\u6362\u65F6\u540E\u53F0\u5B89\u9759\u7ED8\u666F\uFF09</span>
              </label>
              <div class="mc-grid-2">
                <div class="mc-field">
                  <label class="mc-label" for="settings-scene-auto-cooldown">\u81EA\u52A8\u7ED8\u666F\u6700\u77ED\u95F4\u9694\uFF08\u5206\u949F\uFF09</label>
                  <input type="number" class="mc-input" id="settings-scene-auto-cooldown" min="5" max="720" step="1" placeholder="30" />
                </div>
                <div class="mc-field">
                  <label class="mc-label" for="settings-scene-auto-daily-limit">\u6BCF\u65E5\u81EA\u52A8\u7ED8\u666F\u4E0A\u9650</label>
                  <input type="number" class="mc-input" id="settings-scene-auto-daily-limit" min="1" max="50" step="1" placeholder="8" />
                </div>
              </div>
              <div class="mc-field">
                <label class="mc-label" for="settings-scene-auto-decision-gate">\u81EA\u52A8\u7ED8\u666F\u9632\u91CD\u590D\u7701\u6D41\u5F00\u5173\uFF08Laya \u89C6\u89C9\u95E8\u63A7\uFF09</label>
                <select class="mc-select" id="settings-scene-auto-decision-gate">
                  <option value="auto_jev">\u667A\u80FD\u7701\u6D41\u8FC7\u6EE4\uFF08\u81EA\u52A8\u8DF3\u8FC7\u5FAE\u5C0F\u53D8\u5316\uFF0C\u8282\u7701\u751F\u56FE\u989D\u5EA6\uFF09</option>
                  <option value="off">\u5173\u95ED\u667A\u80FD\u8FC7\u6EE4\uFF08\u4EC5\u6309\u65F6\u95F4\u51B7\u5374\u5224\u65AD\uFF09</option>
                </select>
                <div class="mc-hint" id="settings-scene-auto-status">\u5C1A\u672A\u89E6\u53D1\u81EA\u52A8\u7ED8\u666F</div>
              </div>
              <div class="mc-hint">\u9ED8\u8BA4\u5173\u95ED\u907F\u514D\u610F\u5916\u6D88\u8017\u989D\u5EA6\uFF1B\u5F00\u542F\u540E\u53D7\u51B7\u5374\u95F4\u9694\uFF085\uFF5E720 \u5206\u949F\uFF09\u4E0E\u6BCF\u65E5\u4E0A\u9650\uFF081\uFF5E50 \u6B21\uFF09\u4FDD\u62A4\uFF0C\u65B0\u7ED8\u753B\u9762\u540C\u6B65\u6536\u5F55\u8FDB\u65C5\u9014\u624B\u8D26\u4E0E\u966A\u4F34\u4EA7\u51FA\u56FE\u5E93\u3002</div>
            </div>

            <div class="mc-fuse-card" id="settings-photo-autonomy-section">
              <div class="mc-fuse-head">
                <span>\u{1F4F8} \u5230\u8FBE\u7559\u5F71\u4E0E\u89D2\u8272\u81EA\u4E3B\u5206\u4EAB</span>
                <span class="mc-badge">\u7761\u7720\u4E0E\u7FA4\u804A\u4E25\u683C\u5C4F\u853D</span>
              </div>
              <label style="display: flex; align-items: center; gap: 8px; cursor: pointer;">
                <input type="checkbox" id="settings-auto-photo-on-arrival" />
                <span class="mc-label">\u5230\u8FBE\u5730\u70B9\u81EA\u52A8\u7559\u5F71\uFF08\u8DE8\u5730\u70B9\u62B5\u8FBE\u65B0\u5730\u6807\u65F6\u81EA\u52A8\u62CD\u4E00\u5F20\u6B64\u523B\u5B9E\u666F\u5E76\u9489\u5165\u5730\u70B9\u7167\u7247\u9489\uFF0C\u9ED8\u8BA4\u5173\u95ED\uFF09</span>
              </label>
              <div class="mc-field" style="margin-top: 8px;">
                <label class="mc-label" for="settings-autonomous-photo-share-mode">\u89D2\u8272\u81EA\u4E3B\u7559\u5F71\u4E0E\u5206\u4EAB\u7B56\u7565</label>
                <select class="mc-select" id="settings-autonomous-photo-share-mode">
                  <option value="proactive_budget">\u81EA\u4E3B\u7559\u5F71\u5E76\u62E9\u673A\u53D1\u7ED9\u7528\u6237\uFF08\u9ED8\u8BA4\u63A8\u8350 \xB7 \u4EA4\u7531\u966A\u4F34\u4E3B\u63D2\u4EF6\u9884\u7B97\u51B3\u7B56\uFF09</option>
                  <option value="pin_only">\u4EC5\u9759\u9ED8\u7559\u5F71\u5E76\u9489\u5165\u5730\u56FE\uFF08\u4E0D\u4E3B\u52A8\u79C1\u804A\u53D1\u9001\uFF09</option>
                  <option value="off">\u5173\u95ED\u81EA\u4E3B\u7559\u5F71</option>
                </select>
              </div>
              <div class="mc-grid-2">
                <div class="mc-field">
                  <label class="mc-label" for="settings-autonomous-photo-daily-limit">\u6BCF\u65E5\u81EA\u4E3B\u7559\u5F71\u4E0A\u9650\uFF08\u6B21\uFF09</label>
                  <input type="number" class="mc-input" id="settings-autonomous-photo-daily-limit" min="1" max="20" step="1" placeholder="2" />
                </div>
                <div class="mc-field">
                  <label class="mc-label" for="settings-autonomous-photo-cooldown">\u81EA\u4E3B\u7559\u5F71\u51B7\u5374\u95F4\u9694\uFF08\u5206\u949F\uFF09</label>
                  <input type="number" class="mc-input" id="settings-autonomous-photo-cooldown" min="10" max="1440" step="5" placeholder="120" />
                </div>
              </div>
              <div class="mc-hint">\u4EC5\u5728\u79C1\u804A\u89C6\u89D2\u4E0B\u53D1\u751F\u771F\u5B9E\u8DE8\u5730\u70B9\u62B5\u8FBE\u4E14\u89D2\u8272\u6E05\u9192\u65F6\u8BC4\u4F30\uFF1B\u672A\u8FDE\u63A5\u966A\u4F34\u4E3B\u63D2\u4EF6\u65F6\u81EA\u52A8\u5E73\u6ED1\u964D\u7EA7\u4E3A\u4EC5\u9489\u5165\u5730\u56FE\u3002</div>
            </div>

            <label style="display: flex; align-items: center; gap: 8px; cursor: pointer;">
              <input type="checkbox" id="settings-lite-mode" />
              <span class="mc-label">\u5F00\u542F\u4F4E\u529F\u8017\u7701\u7535\u6E32\u67D3\u6A21\u5F0F\uFF08\u964D\u4F4E\u753B\u5E03\u500D\u7387\u4E0E\u8FDE\u7EED\u7C92\u5B50\u52A8\u753B\uFF0C\u9002\u5408\u65E7\u624B\u673A\u7701\u7535\uFF09</span>
            </label>
            <div class="mc-hint" style="margin-top: -4px;">\u5982\u9700\u4E94\u6863\u6027\u80FD\u9884\u8BBE\uFF08\u81EA\u52A8 / \u7701\u7535 / \u5E73\u8861\u63A8\u8350 / \u9AD8\u6027\u80FD / \u517C\u5BB9\uFF09\u30013D \u5EFA\u7B51\u3001\u9AD8\u6E05\u6E05\u6670\u5EA6\u3001\u6E32\u67D3\u6863\u4F4D\u6216\u5B9E\u65F6\u5E27\u7387\u6D6E\u7A97\uFF0C\u8BF7\u70B9\u9876\u90E8\u300C\u26A1 \u6027\u80FD\u8C03\u4F18 &amp; \u5E27\u7387\u6D6E\u7A97\u300D\u3002</div>
            <details class="mc-settings-about-details" id="settings-about-attributions" style="margin-top: 6px;">
              <summary class="mc-label" style="cursor: pointer;">\u5173\u4E8E\u4E0E\u5730\u56FE\u6570\u636E\u5F00\u6E90\u81F4\u8C22</summary>
              <div class="mc-hint" style="margin-top: 6px; line-height: 1.6;">
                \u5E95\u56FE\u4E0E\u5730\u7406\u6570\u636E\u81F4\u8C22\uFF1A\xA9 OpenFreeMap\uFF08MIT / ODbL\uFF09\u3001\xA9 OpenStreetMap contributors\uFF08ODbL 1.0\uFF09\u3001Esri \u5F71\u50CF\u4E0E\u8DEF\u7F51\u3001NASA \u5730\u7403\u89C2\u6D4B\u6570\u636E\u3001EOX \u65E0\u4E91\u536B\u661F\uFF08CC-BY-4.0\uFF09\u3001AWS \u5F00\u6E90\u5730\u5F62\u3001Natural Earth\uFF08CC0\uFF09\u3001\u5F00\u6E90\u5168\u666F\u4E0E\u7EF4\u57FA\u767E\u79D1\uFF08CC-BY-SA-4.0\uFF09\u3002\u5B8C\u6574\u5F00\u6E90\u7EC4\u4EF6\u4E0E\u8BB8\u53EF\u6E05\u5355\u89C1\u4ED3\u5E93 README \u4E0E THIRD_PARTY_NOTICES.md\u3002
              </div>
            </details>
          </div>
          <div class="mc-modal-foot mc-modal-footer">
            <button type="button" class="mc-btn mc-btn-ghost" id="btn-settings-reset-defaults" style="margin-right: auto;">\u6062\u590D\u9ED8\u8BA4</button>
            <button type="button" class="mc-btn" data-close-modal="modal-settings">\u53D6\u6D88</button>
            <button type="submit" class="mc-btn mc-btn-primary" id="btn-settings-save">\u4FDD\u5B58\u5E76\u5E94\u7528</button>
          </div>
        </form>
      </div>
    </div>`;var a={"lazy-settings-markup.js":n};function l(s){return a[s]}export{a as MODULES,l as getModule};
