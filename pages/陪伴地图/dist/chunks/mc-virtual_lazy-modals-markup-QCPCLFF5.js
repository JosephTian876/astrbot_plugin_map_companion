import{a as l}from"./chunk-WDGJN5H5.js?v=1.2.0";var a={};l(a,{LAZY_MODAL_MARKUP:()=>n});var n=Object.freeze({"modal-world-apply-confirm":`    <div class="mc-modal-backdrop" id="modal-world-apply-confirm" role="dialog" aria-modal="true" aria-labelledby="ws-apply-confirm-title">
      <div class="mc-modal mc-modal-card">
        <div class="mc-modal-head mc-modal-header">
          <h2 id="ws-apply-confirm-title">\u{1F6E1}\uFE0F \u5E94\u7528\u4E16\u754C\u65B9\u6848 \xB7 \u5F71\u54CD\u786E\u8BA4</h2>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-world-apply-confirm" aria-label="\u5173\u95ED">\u2715</button>
        </div>
        <div class="mc-modal-body">
          <div class="mc-fuse-card" id="ws-apply-impact-summary" aria-live="polite"></div>
          <div class="mc-field">
            <span class="mc-label">\u9009\u62E9\u5B89\u5168\u5E94\u7528\u65B9\u5F0F</span>
            <label class="mc-ws-mode-option is-selected" data-apply-mode="new_profile">
              <input type="radio" name="ws-apply-mode" value="new_profile" checked />
              <div>
                <strong>1. \u65B0\u5EFA\u72EC\u7ACB\u65B9\u6848\u5B58\u6863\uFF08\u5B89\u5168\u9ED8\u8BA4 \xB7 \u96F6\u8986\u76D6\uFF09</strong>
                <div class="mc-hint">\u5C06\u6A21\u677F\u5B58\u4E3A\u72EC\u7ACB\u4E16\u754C\u65B9\u6848\uFF0C\u4E0D\u8986\u76D6\u5F53\u524D\u4E16\u754C\uFF0C\u4E5F\u4E0D\u4F1A\u64C5\u81EA\u79FB\u8D70\u4F19\u4F34\u4F4D\u7F6E\u3002</div>
              </div>
            </label>
            <div class="mc-fuse-card" id="ws-apply-opt-new-profile">
              <div class="mc-field">
                <label class="mc-label" for="ws-apply-profile-name">\u65B0\u65B9\u6848\u5B58\u6863\u540D\u79F0</label>
                <input type="text" class="mc-input" id="ws-apply-profile-name" />
              </div>
              <label style="display:flex;align-items:center;gap:8px;cursor:pointer;">
                <input type="checkbox" id="ws-apply-move-char" />
                <span class="mc-hint">\u540C\u65F6\u7ACB\u5373\u5207\u6362\u5230\u65B0\u65B9\u6848\u5E76\u8FDB\u5165\u5176\u8D77\u70B9\u4F4D\u7F6E\uFF08\u9ED8\u8BA4\u5173\u95ED\u4EE5\u4FDD\u62A4\u5F53\u524D\u884C\u7A0B\uFF09</span>
              </label>
            </div>

            <label class="mc-ws-mode-option" data-apply-mode="indoor_only">
              <input type="radio" name="ws-apply-mode" value="indoor_only" />
              <div>
                <strong>2. \u4EC5\u5957\u7528\u5BA4\u5185\u6237\u578B\u4E0E\u8F6F\u88C5\u98CE\u683C</strong>
                <div class="mc-hint">\u4EC5\u66FF\u6362\u9009\u5B9A\u5EFA\u7B51\u7684\u5BA4\u5185\u623F\u95F4\u4E0E\u98CE\u683C\uFF0C\u5F53\u524D\u4E16\u754C\u5730\u56FE\u3001\u5730\u6807\u4E0E\u4F19\u4F34\u57CE\u5E02 100% \u4FDD\u6301\u4E0D\u53D8\u3002</div>
              </div>
            </label>
            <div class="mc-fuse-card" id="ws-apply-opt-indoor-only" hidden>
              <div class="mc-field">
                <label class="mc-label" for="ws-apply-indoor-target">\u9009\u62E9\u8981\u66F4\u65B0\u6237\u578B\u7684\u5EFA\u7B51\u5730\u70B9</label>
                <select class="mc-select" id="ws-apply-indoor-target"></select>
              </div>
            </div>

            <label class="mc-ws-mode-option" data-apply-mode="switch_world">
              <input type="radio" name="ws-apply-mode" value="switch_world" />
              <div>
                <strong>3. \u5207\u6362\u6D3B\u8DC3\u4E16\u754C</strong>
                <div class="mc-hint">\u5DF2\u6709\u5BF9\u5E94\u4E16\u754C\u65F6\uFF0C\u8FD4\u56DE\u8BE5\u4E16\u754C\u3002\u9996\u6B21\u4F7F\u7528\u65F6\uFF0C\u6309\u6A21\u677F\u65B0\u5EFA\u4E16\u754C\u3002\u5207\u6362\u524D\u4F1A\u4FDD\u5B58\u56DE\u6863\u70B9\u3002</div>
              </div>
            </label>
            <div class="mc-fuse-card" id="ws-apply-opt-switch-world" hidden>
              <label style="display:flex;align-items:center;gap:8px;cursor:pointer;">
                <input type="checkbox" id="ws-apply-keep-loc" />
                <span class="mc-hint">\u4FDD\u7559\u4F19\u4F34\u5F53\u524D\u5750\u6807\u4E0E\u72B6\u6001\u6458\u8981\uFF08\u9ED8\u8BA4\u4F7F\u7528\u76EE\u6807\u4E16\u754C\u4FDD\u5B58\u7684\u4F4D\u7F6E\u6216\u65B0\u4E16\u754C\u8D77\u70B9\uFF09</span>
              </label>
            </div>
          </div>
        </div>
        <div class="mc-modal-foot mc-modal-footer">
          <button type="button" class="mc-btn" data-close-modal="modal-world-apply-confirm">\u53D6\u6D88</button>
          <button type="button" class="mc-btn mc-btn-primary" id="btn-confirm-apply-template">\u2728 \u786E\u8BA4\u5E94\u7528\u6B64\u65B9\u6848</button>
        </div>
      </div>
    </div>`,"modal-ai-builder":`    <div class="mc-modal-backdrop" id="modal-ai-builder" role="dialog" aria-modal="true" aria-labelledby="ai-builder-title">
      <div class="mc-modal mc-modal-card">
        <div class="mc-modal-head mc-modal-header">
          <h2 id="ai-builder-title">\u2728 \u5BF9\u8BDD\u5F0F\u521B\u5EFA\u65B0\u4E16\u754C</h2>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-ai-builder" aria-label="\u5173\u95ED">\u2715</button>
        </div>
        <form id="ai-builder-form">
          <div class="mc-modal-body">
            <div class="mc-field">
              <label class="mc-label" for="ai-builder-prompt">\u7528\u4E00\u53E5\u8BDD\u63CF\u8FF0\u4F60\u60F3\u53BB\u7684\u4E16\u754C\u3001\u57CE\u5E02\u6216\u7406\u60F3\u5C45\u6240</label>
              <textarea class="mc-textarea" id="ai-builder-prompt" required placeholder="\u4F8B\u5982\uFF1A\u5E2E\u6211\u5EFA\u4E00\u4E2A\u5317\u6D77\u9053\u5C0F\u6A3D\u6D77\u8FB9\u6728\u5C4B\u4E0E\u65E7\u8FD0\u6CB3\u4E66\u5E97\u3001\u73BB\u7483\u5DE5\u574A\u3001\u96EA\u591C\u7535\u8F66\u7AD9\u7684\u81EA\u8BBE\u5C0F\u9547\u4E16\u754C\uFF0C\u98CE\u683C\u6E29\u6696\u5B89\u9759\u3002"></textarea>
            </div>
            <div class="mc-grid-2">
              <div class="mc-field">
                <label class="mc-label" for="ai-builder-mode">\u4E16\u754C\u6A21\u5F0F</label>
                <select class="mc-select" id="ai-builder-mode">
                  <option value="custom">\u624B\u7ED8\u63D2\u753B\u77E2\u91CF\u4E16\u754C</option>
                  <option value="real">\u771F\u5B9E\u5730\u7403\u5750\u6807\u4E16\u754C</option>
                </select>
              </div>
              <div class="mc-field">
                <label class="mc-label" for="ai-builder-theme">\u521D\u59CB\u89C6\u89C9\u4E3B\u9898</label>
                <select class="mc-select" id="ai-builder-theme">
                  <option value="dawn">\u6668\u96FE\uFF08\u6D45\u6696\u7EB8\u611F\uFF09</option>
                  <option value="courtyard">\u5EAD\u9662\uFF08\u65E5\u95F4\u8349\u7EFF\uFF09</option>
                  <option value="dusk">\u66AE\u8272\uFF08\u6696\u7425\u73C0\u9676\u571F\uFF09</option>
                  <option value="night">\u591C\u8BFB\uFF08\u975B\u84DD\u6708\u767D\uFF09</option>
                  <option value="walnut">\u6DF1\u6797\uFF08\u80E1\u6843\u6728\u6DF1\u8C03\uFF09</option>
                  <option value="contrast">\u9AD8\u5BF9\u6BD4\uFF08\u7EAF\u767D\u6E05\u6670\uFF09</option>
                </select>
              </div>
            </div>
            <p class="mc-hint">\u96F6\u95E8\u69DB\uFF1A\u81EA\u52A8\u89E3\u6790\u63CF\u8FF0\u5E76\u751F\u6210\u5730\u70B9\u3001\u8DEF\u7EBF\u4E0E\u5BA4\u5185\u5C45\u6240\u3002</p>
          </div>
          <div class="mc-modal-foot mc-modal-footer">
            <button type="button" class="mc-btn" data-close-modal="modal-ai-builder">\u53D6\u6D88</button>
            <button type="submit" class="mc-btn mc-btn-primary" id="btn-submit-ai-builder">\u751F\u6210\u5E76\u8FDB\u5165\u4E16\u754C</button>
          </div>
        </form>
      </div>
    </div>`,"modal-photo-lightbox":`    <div class="mc-modal-backdrop" id="modal-photo-lightbox" role="dialog" aria-modal="true" aria-labelledby="lightbox-title">
      <div class="mc-modal mc-modal-card">
        <div class="mc-modal-head mc-modal-header">
          <h2 id="lightbox-title">\u{1F4F7} \u5730\u70B9\u7167\u7247\u9489</h2>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-photo-lightbox" aria-label="\u5173\u95ED">\u2715</button>
        </div>
        <div class="mc-modal-body" id="photo-lightbox-body"></div>
      </div>
    </div>`,"modal-add-photo":`    <div class="mc-modal-backdrop" id="modal-add-photo" role="dialog" aria-modal="true" aria-labelledby="add-photo-title">
      <div class="mc-modal mc-modal-card">
        <div class="mc-modal-head mc-modal-header">
          <h2 id="add-photo-title">\u{1F4F7} \u5728\u5730\u70B9\u9489\u4E00\u5F20\u7167\u7247</h2>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-add-photo" aria-label="\u5173\u95ED">\u2715</button>
        </div>
        <form id="add-photo-form">
          <div class="mc-modal-body">
            <div class="mc-field">
              <label class="mc-label" for="photo-place-select">\u9009\u62E9\u5730\u70B9</label>
              <select class="mc-select" id="photo-place-select"></select>
              <span id="photo-form-status" class="mc-hint" role="status"></span>
            </div>

            <!-- \u5FEB\u6377\u5B9E\u666F\u6765\u6E90\u64CD\u4F5C -->
            <div class="mc-fuse-card">
              <div class="mc-fuse-head">
                <span>\u2728 \u5FEB\u6377\u83B7\u53D6\u771F\u5B9E\u7167\u7247</span>
              </div>
              <div class="mc-action-row" style="margin-top: 2px;">
                <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-photo-generate-ai">\u{1F3A8} \u8C03\u7528\u751F\u56FE\u7ED8\u5236\u6B64\u5730\u7167\u7247</button>
                <button type="button" class="mc-btn mc-btn-sm" id="btn-photo-upload-local">\u{1F4F7} \u4E0A\u4F20\u672C\u5730\u56FE\u7247</button>
                <button type="button" class="mc-btn mc-btn-quiet mc-btn-sm" id="btn-photo-sync-companion">\u{1F504} \u540C\u6B65\u966A\u4F34\u63D2\u4EF6\u751F\u6D3B\u7167</button>
                <button type="button" class="mc-btn mc-btn-sm" id="btn-photo-remove-file" hidden>\u53D6\u6D88\u9009\u56FE</button>
                <input type="file" id="photo-local-file" accept="image/png,image/jpeg,image/webp" hidden />
              </div>
              <div class="mc-hint" id="photo-upload-preview-note" role="status">\u652F\u6301 PNG / JPEG / WebP\uFF08\u2264 8 MB\uFF09\uFF0C\u6216\u76F4\u63A5\u540C\u6B65\u966A\u4F34\u63D2\u4EF6\u5DF2\u6709\u751F\u6D3B\u7167\uFF08\u96F6\u989D\u5916\u8D39\u7528\uFF09\u3002</div>
            </div>

            <div class="mc-field">
              <label class="mc-label" for="photo-caption-input">\u7167\u7247\u914D\u6587</label>
              <input type="text" class="mc-input" id="photo-caption-input" required placeholder="\u8BB0\u5F55\u6B64\u523B\u7684\u5149\u7EBF\u3001\u5929\u6C14\u6216\u5FC3\u60C5\u2026" />
            </div>
            <div class="mc-field">
              <label class="mc-label" for="photo-url-input">\u6216\u586B\u5199\u56FE\u7247\u94FE\u63A5\uFF08HTTPS \u56FE\u7247\u5730\u5740\uFF09</label>
              <input type="url" class="mc-input" id="photo-url-input" placeholder="https://..." />
            </div>
          </div>
          <div class="mc-modal-foot mc-modal-footer">
            <button type="button" class="mc-btn" data-close-modal="modal-add-photo">\u53D6\u6D88</button>
            <button type="submit" class="mc-btn mc-btn-primary" id="btn-submit-add-photo">\u9489\u5230\u5730\u56FE\u4E0A</button>
          </div>
        </form>
      </div>
    </div>`,"modal-add-memory":`    <div class="mc-modal-backdrop" id="modal-add-memory" role="dialog" aria-modal="true" aria-labelledby="add-memory-title">
      <div class="mc-modal mc-modal-card">
        <div class="mc-modal-head mc-modal-header">
          <h2 id="add-memory-title">\u{1F48C} \u5C01\u5B58\u5730\u70B9\u8BB0\u5FC6\u80F6\u56CA</h2>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-add-memory" aria-label="\u5173\u95ED">\u2715</button>
        </div>
        <form id="add-memory-form">
          <div class="mc-modal-body">
            <div class="mc-field">
              <label class="mc-label" for="memory-place-select">\u5173\u8054\u5730\u70B9</label>
              <select class="mc-select" id="memory-place-select"></select>
              <span id="memory-form-status" class="mc-hint" role="status"></span>
            </div>
            <div class="mc-field">
              <label class="mc-label" for="memory-title-input">\u8BB0\u5FC6\u6807\u9898</label>
              <input type="text" class="mc-input" id="memory-title-input" required placeholder="\u4F8B\u5982\uFF1A\u51AC\u591C\u96EA\u505C\u524D\u7684\u7EA6\u5B9A" />
            </div>
            <div class="mc-field">
              <label class="mc-label" for="memory-content-input">\u8BB0\u5FC6\u6B63\u6587</label>
              <textarea class="mc-textarea" id="memory-content-input" required placeholder="\u5199\u4E0B\u4E0E\u8FD9\u4E2A\u5730\u70B9\u76F8\u8FDE\u7684\u5BF9\u8BDD\u3001\u7EA6\u4F1A\u6216\u7247\u6BB5\u2026"></textarea>
            </div>
          </div>
          <div class="mc-modal-foot mc-modal-footer">
            <button type="button" class="mc-btn" data-close-modal="modal-add-memory">\u53D6\u6D88</button>
            <button type="submit" class="mc-btn mc-btn-primary">\u5C01\u5B58\u8BB0\u5FC6</button>
          </div>
        </form>
      </div>
    </div>`,"modal-preview-gate":`    <div class="mc-modal-backdrop" id="modal-preview-gate" role="dialog" aria-modal="true" aria-labelledby="preview-gate-title">
      <div class="mc-modal mc-modal-card mc-modal-wide">
        <div class="mc-modal-head mc-modal-header">
          <h2 id="preview-gate-title">\u{1F4F1} \u624B\u673A\u5E03\u5C40\u9884\u89C8</h2>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-preview-gate" aria-label="\u5173\u95ED">\u2715</button>
        </div>
        <div class="mc-modal-body">
          <p class="mc-hint">\u8FD9\u662F\u968F\u53EF\u7528\u5BBD\u5EA6\u7F29\u653E\u7684\u793A\u610F\u56FE\u3002\u5206\u4EAB\u524D\u8BF7\u68C0\u67E5\u6587\u5B57\u3001\u5730\u6807\u548C\u5934\u50CF\u3002</p>
          <div class="mc-preview-gate-grid">
            <div class="mc-phone-frame">
              <div class="mc-phone-bar">
                <span>\u7B49\u6BD4\u7F29\u7565\u56FE</span>
                <span id="preview-gate-world-tag">--</span>
              </div>
              <div class="mc-phone-stage" id="preview-gate-map-slot"></div>
            </div>
            <div class="mc-portrait-check-card">
              <h3 class="mc-card-title">\u{1F3A8} \u89D2\u8272\u5934\u50CF\u4E0E\u4E3B\u9898\u8272\u6838\u5BF9</h3>
              <div id="preview-gate-portrait-slot" style="display: flex; align-items: center; justify-content: center; background: var(--mc-surface-sunken); border-radius: var(--mc-r-sm); overflow: hidden;"></div>
              <div class="mc-hint" id="preview-gate-checklist">
                \u8BF7\u68C0\u67E5\u5730\u6807\u540D\u79F0\u80FD\u5426\u8BFB\u6E05\u3001\u76F8\u90BB\u6807\u7B7E\u662F\u5426\u91CD\u53E0\uFF0C\u4EE5\u53CA\u5934\u50CF\u4E0E\u80CC\u666F\u7684\u5BF9\u6BD4\u3002
              </div>
            </div>
          </div>
        </div>
        <div class="mc-modal-foot mc-modal-footer">
          <button type="button" class="mc-btn mc-btn-primary" data-close-modal="modal-preview-gate">\u9884\u89C8\u5B8C\u6210</button>
        </div>
      </div>
    </div>`,"modal-art-studio":`    <div class="mc-modal-backdrop" id="modal-art-studio" role="dialog" aria-modal="true" aria-labelledby="art-studio-title">
      <div class="mc-modal mc-modal-card mc-art-studio-modal">
        <div class="mc-modal-head mc-modal-header">
          <h2 id="art-studio-title">\u{1F3A8} AI \u7CBE\u7ED8\u4E0E\u5C40\u90E8\u8499\u7248\u6539\u56FE\u5DE5\u574A</h2>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-art-studio" aria-label="\u5173\u95ED">\u2715</button>
        </div>
        <div class="mc-modal-body">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
            <div class="mc-studio-tabs" role="tablist" aria-label="\u7CBE\u7ED8\u5DE5\u574A\u6A21\u5F0F">
              <button type="button" class="mc-studio-tab is-active" data-art-studio-tab="generate">\u2728 \u53C2\u8003\u56FE\u751F\u56FE</button>
              <button type="button" class="mc-studio-tab" data-art-studio-tab="mask">\u{1F58C}\uFE0F \u5C40\u90E8\u8499\u7248\u6539\u56FE</button>
            </div>
            <span class="mc-hint" id="art-studio-provider-hint">\u81EA\u52A8\u8FDE\u63A5\u5DF2\u914D\u7F6E\u7684\u751F\u56FE\u670D\u52A1\uFF0C\u7ED3\u679C\u6C38\u4E45\u4FDD\u5B58\u5728\u672C\u5730\u3002</span>
          </div>
          <div class="mc-hint" id="art-studio-new-version-bar" role="status" aria-live="polite" hidden style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 10px;border-radius:var(--mc-r-sm);background:var(--mc-surface-sunken);"></div>

          <!-- \u9762\u677F 1\uFF1A\u53C2\u8003\u56FE\u751F\u56FE + \u5F53\u524D\u77E2\u91CF\u7ED3\u6784\u53C2\u8003 -->
          <div class="mc-studio-panel" id="art-studio-panel-generate">
            <div class="mc-field">
              <label class="mc-label" for="art-studio-style-input">\u753B\u98CE\u4E0E\u6C1B\u56F4\u8865\u5145\u8BF4\u660E\uFF08\u53EF\u9009\uFF09</label>
              <input type="text" class="mc-input" id="art-studio-style-input" placeholder="\u4F8B\u5982\uFF1A\u6E29\u6696\u5EFA\u7B51\u6C34\u5F69\u624B\u7ED8\u3001\u67D4\u548C\u5348\u540E\u9633\u5149\u3001\u6E05\u6670\u539F\u6728\u7EB9\u7406\uFF0C\u753B\u9762\u4E0D\u8981\u51FA\u73B0\u4EFB\u4F55\u6587\u5B57" />
            </div>

            <label style="display:flex;align-items:center;gap:8px;cursor:pointer;">
              <input type="checkbox" id="art-studio-use-structure" checked />
              <span class="mc-label" id="art-studio-struct-label">\u{1F4D0} \u4EE5\u5F53\u524D\u77E2\u91CF\u5E03\u5C40\u4E3A\u7ED3\u6784\u53C2\u8003\uFF08\u4E0D\u542B\u7167\u7247\u3001\u5934\u50CF\u4E0E\u6587\u5B57\uFF09</span>
            </label>

            <div class="mc-field">
              <label class="mc-label" for="art-studio-strength">\u53C2\u8003\u91CD\u7ED8\u5F3A\u5EA6\uFF08\u8D8A\u4F4E\u8D8A\u8D34\u8FD1\u539F\u5E03\u5C40\u7ED3\u6784\uFF0C\u8D8A\u9AD8\u521B\u610F\u53D8\u5316\u8D8A\u4E30\u5BCC\uFF09</label>
              <div class="mc-slider-row">
                <input type="range" id="art-studio-strength" min="0.25" max="0.90" step="0.05" value="0.65" />
                <span class="mc-slider-val" id="art-studio-strength-val">0.65</span>
              </div>
            </div>

            <div class="mc-action-row" style="margin-top:0;">
              <button type="button" class="mc-btn mc-btn-primary" id="btn-art-studio-generate">\u2728 \u5F00\u59CB\u751F\u6210 AI \u7CBE\u7ED8\u5E95\u56FE</button>
            </div>
          </div>

          <!-- \u5171\u4EAB\u53EF\u89C1\u53C2\u8003\u7D20\u6750\u533A\uFF08\u751F\u6210\u9875\u4E0E\u8499\u7248\u9875\u5171\u7528\uFF09 -->
          <div class="mc-field" id="art-studio-shared-refs">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;">
              <span class="mc-label">\u672C\u6B21\u63D0\u4EA4\u53C2\u8003\u7D20\u6750\uFF08\u5E95\u56FE / \u7ED3\u6784\u56FE / \u6700\u591A 3 \u5F20\u53C2\u8003\u56FE\uFF09</span>
              <button type="button" class="mc-btn mc-btn-sm" id="btn-art-studio-add-ref">\uFF0B \u6DFB\u52A0\u53C2\u8003\u56FE</button>
              <input type="file" id="input-art-studio-ref-file" accept="image/png,image/jpeg,image/webp" multiple hidden />
            </div>
            <div class="mc-ref-thumbs" id="art-studio-ref-thumbs"></div>
          </div>

          <!-- \u9762\u677F 2\uFF1A\u4EA4\u4E92\u5F0F\u5C40\u90E8\u8499\u7248\u6D82\u62B9\u6539\u56FE -->
          <div class="mc-studio-panel" id="art-studio-panel-mask" hidden>
            <div class="mc-mask-toolbar">
              <div class="mc-mask-tool-group">
                <button type="button" class="mc-btn mc-btn-sm mc-mask-tool-btn is-active" id="btn-mask-tool-brush">\u{1F58C}\uFE0F \u6D82\u62B9\u753B\u7B14</button>
                <button type="button" class="mc-btn mc-btn-sm mc-mask-tool-btn" id="btn-mask-tool-eraser">\u{1F9FD} \u6A61\u76AE\u64E6</button>
                <span class="mc-hint">\u7B14\u5237</span>
                <input type="range" id="art-studio-brush-size" min="12" max="88" step="2" value="36" style="width:96px;" />
                <span class="mc-slider-val" id="art-studio-brush-val" style="min-width:36px;">36px</span>
              </div>
              <div class="mc-mask-tool-group">
                <button type="button" class="mc-btn mc-btn-sm" id="btn-mask-undo">\u21A9 \u64A4\u9500</button>
                <button type="button" class="mc-btn mc-btn-sm" id="btn-mask-clear">\u{1F5D1}\uFE0F \u6E05\u7A7A</button>
              </div>
            </div>

            <div class="mc-mask-stage-wrap" id="art-studio-mask-stage">
              <canvas id="art-studio-base-canvas"></canvas>
              <canvas class="mc-mask-overlay-canvas" id="art-studio-mask-canvas" aria-label="\u5C40\u90E8\u6539\u56FE\u8499\u7248\u753B\u5E03"></canvas>
            </div>

            <div class="mc-field">
              <label class="mc-label" for="art-studio-mask-prompt">\u5728\u6A59\u8272\u6D82\u62B9\u533A\u57DF\u5185\u8981\u6539\u6210\u4EC0\u4E48\uFF1F\uFF08\u672A\u6D82\u62B9\u533A\u57DF\u81EA\u52A8 100% \u50CF\u7D20\u4FDD\u7559\uFF09</label>
              <input type="text" class="mc-input" id="art-studio-mask-prompt" placeholder="\u4F8B\u5982\uFF1A\u628A\u8FD9\u5757\u533A\u57DF\u7684\u6C99\u53D1\u6362\u6210\u65E5\u5F0F\u69BB\u69BB\u7C73\u77EE\u8336\u51E0\u548C\u6696\u8272\u843D\u5730\u706F" />
            </div>

            <div class="mc-field">
              <label class="mc-label" for="art-studio-mask-strength">\u5C40\u90E8\u6539\u56FE\u5F3A\u5EA6</label>
              <div class="mc-slider-row">
                <input type="range" id="art-studio-mask-strength" min="0.25" max="0.90" step="0.05" value="0.72" />
                <span class="mc-slider-val" id="art-studio-mask-strength-val">0.72</span>
              </div>
            </div>

            <div class="mc-action-row" style="margin-top:0;">
              <button type="button" class="mc-btn mc-btn-primary" id="btn-art-studio-mask-submit">\u{1F58C}\uFE0F \u6267\u884C\u5C40\u90E8\u8499\u7248\u6539\u56FE</button>
            </div>
          </div>

          <!-- \u5E95\u90E8\u5386\u53F2\u7248\u672C\u56DE\u9000\u6761\uFF08\u6700\u591A 8 \u4E2A\u7248\u672C\uFF09 -->
          <div class="mc-history-section">
            <div style="display:flex;align-items:center;justify-content:space-between;">
              <strong style="font-size:13px;">\u{1F570}\uFE0F \u5386\u53F2\u7248\u672C\uFF08\u70B9\u51FB\u4EFB\u610F\u7F29\u7565\u56FE\u4E00\u952E\u56DE\u9000\uFF09</strong>
              <span class="mc-hint">\u81EA\u52A8\u4FDD\u7559\u6700\u8FD1 8 \u4E2A\u7248\u672C</span>
            </div>
            <div class="mc-history-strip" id="art-studio-history-strip"></div>
          </div>
        </div>
        <div class="mc-modal-foot mc-modal-footer">
          <button type="button" class="mc-btn" data-close-modal="modal-art-studio">\u5173\u95ED\u5DE5\u574A</button>
        </div>
      </div>
    </div>

    <!-- \u5168\u5C4F\u573A\u666F\u8D4F\u56FE\u706F\u7BB1\uFF08\u6EDA\u8F6E\u7F29\u653E + \u62D6\u62FD\u5E73\u79FB + 1\u952E\u4E0B\u8F7D\u539F\u56FE\uFF09 -->
    <div class="mc-scene-lightbox" id="scene-art-lightbox" role="dialog" aria-modal="true" aria-label="\u5168\u5C4F\u8D4F\u56FE" hidden>
      <div class="mc-scene-lb-bar">
        <span class="mc-scene-lb-title" id="scene-art-lb-title">\u6B64\u523B\u573A\u666F\u753B\u4F5C</span>
        <div class="mc-scene-lb-tools">
          <button type="button" class="mc-scene-glass-btn" id="btn-scene-lb-zoom-out" title="\u7F29\u5C0F">\uFF0D</button>
          <span class="mc-scene-lb-pct" id="scene-art-lb-zoom-pct">100%</span>
          <button type="button" class="mc-scene-glass-btn" id="btn-scene-lb-zoom-in" title="\u653E\u5927">\uFF0B</button>
          <button type="button" class="mc-scene-glass-btn" id="btn-scene-lb-zoom-reset" title="\u539F\u59CB\u5C3A\u5BF8">1:1</button>
          <button type="button" class="mc-scene-glass-btn mc-scene-art-cta" id="btn-scene-lb-download">\u2B07\uFE0F \u4E0B\u8F7D\u539F\u56FE</button>
        </div>
        <button type="button" class="mc-scene-glass-btn" id="btn-scene-lb-close" aria-label="\u5173\u95ED\u8D4F\u56FE">\u2715</button>
      </div>
      <div class="mc-scene-lb-stage" id="scene-art-lb-stage">
        <img id="scene-art-lb-img" alt="\u6B64\u523B\u573A\u666F\u9AD8\u6E05\u753B\u4F5C" draggable="false" />
      </div>
    </div>`,"modal-global-search":`    <div class="mc-gs-backdrop" id="modal-global-search" role="dialog" aria-modal="true" aria-label="\u5168\u5C40\u5FEB\u901F\u641C\u7D22">
      <div class="mc-gs-modal">
        <div class="mc-gs-input-row">
          <span class="mc-gs-input-ico" aria-hidden="true">\u{1F50D}</span>
          <input
            type="search"
            class="mc-gs-input"
            id="global-search-input"
            role="combobox"
            aria-controls="global-search-results"
            aria-expanded="false"
            aria-autocomplete="list"
            placeholder="\u641C\u7D22\u89C6\u56FE\u3001\u5730\u6807\u3001\u623F\u95F4\u3001\u5BB6\u5177\u3001\u65C5\u9014\u624B\u8D26\u3001\u5DE5\u574A\u6216\u4EFB\u610F\u8BBE\u7F6E\uFF08\u652F\u6301\u4E2D\u6587 / \u62FC\u97F3\u9996\u5B57\u6BCD\uFF09\u2026"
            autocomplete="off"
            aria-label="\u5168\u5C40\u641C\u7D22\u8F93\u5165\u6846"
          />
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" id="btn-global-search-clear" hidden aria-label="\u6E05\u7A7A\u8F93\u5165">\u6E05\u7A7A</button>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" id="btn-global-search-close" aria-label="\u5173\u95ED\u5168\u5C40\u641C\u7D22">Esc</button>
        </div>
        <div class="mc-gs-chips" id="global-search-chips" role="group" aria-label="\u641C\u7D22\u5206\u7C7B\u8FC7\u6EE4"></div>
        <div class="mc-gs-results" id="global-search-results" role="listbox" aria-label="\u641C\u7D22\u7ED3\u679C\u5217\u8868"></div>
        <div class="mc-gs-foot">
          <span id="global-search-status" role="status" aria-live="polite">6 \u5C42\u5168\u8986\u76D6 \xB7 \u652F\u6301\u4E2D\u6587 / \u62FC\u97F3\u9996\u5B57\u6BCD / \u540C\u4E49\u8BCD</span>
          <span class="mc-kbd-hint">Ctrl K</span>
        </div>
      </div>
    </div>`,"modal-travel-album":`    <div class="mc-modal-backdrop" id="modal-travel-album" role="dialog" aria-modal="true" aria-labelledby="travel-album-title">
      <div class="mc-modal mc-modal-card mc-modal-wide">
        <div class="mc-modal-head mc-modal-header">
          <div style="display:flex;align-items:center;gap:8px;">
            <h2 id="travel-album-title">\u{1F4EE} \u65C5\u9014\u624B\u8D26\u4E0E\u590D\u53E4\u660E\u4FE1\u7247</h2>
            <span class="mc-badge mc-badge-accent" id="album-count-badge">0 \u5E27\u624B\u8D26</span>
          </div>
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-album-replay" title="\u5728 3D \u5730\u7403\u4E0A\u6CBF\u65C5\u9014\u8DB3\u8FF9\u4E0E\u660E\u4FE1\u7247\u5E73\u6ED1\u98DE\u8D8A\u91CD\u6E29">\u25B6 \u91CD\u6E29\u65C5\u9014</button>
            <button type="button" class="mc-btn mc-btn-sm" id="btn-album-export-gpx" title="\u5BFC\u51FA\u6807\u51C6 GPX 1.1 \u8F68\u8FF9\u6587\u4EF6">\u2B07 GPX</button>
            <button type="button" class="mc-btn mc-btn-sm" id="btn-album-export-geojson" title="\u5BFC\u51FA RFC 7946 GeoJSON \u8DEF\u7EBF\u4E0E\u8DB3\u8FF9\u70B9">\u2B07 GeoJSON</button>
            <button type="button" class="mc-btn mc-btn-sm" id="btn-album-refresh">\u{1F504} \u5237\u65B0</button>
            <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-travel-album" aria-label="\u5173\u95ED\u65C5\u9014\u624B\u8D26">\u2715</button>
          </div>
        </div>
        <div class="mc-modal-body">
          <div class="mc-album-chips" id="album-city-filters" role="tablist" aria-label="\u6309\u57CE\u5E02\u7B5B\u9009\u624B\u8D26"></div>
          <div id="travel-album-body"></div>
        </div>
        <div class="mc-modal-foot mc-modal-footer">
          <span class="mc-hint" style="margin-right:auto;">\u7EAF\u672C\u5730\u753B\u5E03\u88C5\u88F1\u7ED8\u5236\uFF0C\u542B\u590D\u53E4\u57CE\u5E02\u65E5\u671F\u90AE\u6233\uFF0C\u4E00\u952E\u5BFC\u51FA\u9AD8\u6E05\u660E\u4FE1\u7247\u56FE\u7247</span>
          <button type="button" class="mc-btn mc-btn-primary" data-close-modal="modal-travel-album">\u6536\u8D77\u624B\u8D26</button>
        </div>
      </div>
    </div>`,"modal-memory-detail":`    <div class="mc-modal-backdrop" id="modal-memory-detail" role="dialog" aria-modal="true" aria-labelledby="memory-detail-title">
      <div class="mc-modal mc-modal-card">
        <div class="mc-modal-head mc-modal-header">
          <h2 id="memory-detail-title">\u{1F48C} \u8BB0\u5FC6\u80F6\u56CA\u8BE6\u60C5</h2>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-memory-detail" aria-label="\u5173\u95ED\u8BB0\u5FC6\u80F6\u56CA\u8BE6\u60C5">\u2715</button>
        </div>
        <div class="mc-modal-body" id="memory-detail-body"></div>
      </div>
    </div>`,"modal-skill-guide":`    <div class="mc-modal-backdrop" id="modal-skill-guide" role="dialog" aria-modal="true" aria-labelledby="skill-guide-title">
      <div class="mc-modal mc-modal-card">
        <div class="mc-modal-head mc-modal-header">
          <h2 id="skill-guide-title">\u{1F9E9} \u5185\u7F6E\u6280\u80FD\u6307\u5357 \xB7 world-architect</h2>
          <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" data-close-modal="modal-skill-guide" aria-label="\u5173\u95ED\u6280\u80FD\u6307\u5357">\u2715</button>
        </div>
        <div class="mc-modal-body" id="skill-guide-body"></div>
        <div class="mc-modal-foot mc-modal-footer">
          <button type="button" class="mc-btn mc-btn-sm" id="btn-skill-open-models">\u{1F9E0} \u6A21\u578B\u914D\u7F6E</button>
          <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-skill-open-workshop">\u{1F6E0}\uFE0F \u6253\u5F00\u4E16\u754C\u5DE5\u574A</button>
        </div>
      </div>
    </div>`});var s={"lazy-modals-markup.js":a};function d(t){return s[t]}export{s as MODULES,d as getModule};
