import{a as s}from"./chunk-UWLWW6PI.js?v=1.3.2";var t={};s(t,{LAZY_VIEW_MARKUP:()=>a});var a=Object.freeze({custom:`            <div class="mc-custom-world-wrap" id="custom-world-root">
              <div class="mc-vector-backdrop-bar" id="vector-backdrop-bar">
                <div class="mc-backdrop-toolbar" role="toolbar" aria-label="\u624B\u7ED8\u5730\u56FE\u5E95\u56FE\u6A21\u5F0F">
                  <button type="button" class="mc-btn mc-btn-sm mc-btn-primary mc-vector-back-btn" id="btn-vector-back-3d" title="\u8FD4\u56DE 3D \u7ACB\u4F53\u5730\u7403\u4E0E\u57CE\u5E02\u5730\u56FE">\u2190 \u8FD4\u56DE 3D \u5730\u56FE</button>
                  <div class="mc-backdrop-seg" role="tablist" aria-label="\u77E2\u91CF\u56FE\u5E95\u56FE\u5207\u6362">
                    <button type="button" class="mc-backdrop-seg-btn is-active" data-vector-backdrop-mode="vector" title="\u96F6\u8D39\u7528\u624B\u7ED8\u77E2\u91CF\u5730\u5F62\uFF08\u9ED8\u8BA4\uFF09">\u{1F4D0} \u77E2\u91CF\u5EFA\u7B51\u624B\u7ED8</button>
                    <button type="button" class="mc-backdrop-seg-btn" data-vector-backdrop-mode="ai_art" title="AI \u7CBE\u7ED8\u624B\u7ED8\u6C34\u5F69\u5730\u56FE\u5E95\u56FE\uFF0C\u6C38\u4E45\u7F13\u5B58\u5728\u672C\u5730">\u{1F3A8} AI \u7CBE\u7ED8\u5E95\u56FE</button>
                    <button type="button" class="mc-backdrop-seg-btn" data-vector-backdrop-mode="custom_image" title="\u4E0A\u4F20\u81EA\u5B9A\u4E49\u5730\u56FE\u56FE\u7247">\u{1F5BC}\uFE0F \u81EA\u4F20\u5E95\u56FE</button>
                  </div>
                  <div class="mc-backdrop-actions">
                    <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-vector-open-art-studio" title="\u53C2\u8003\u56FE\u751F\u56FE\u3001\u5C40\u90E8\u8499\u7248\u6539\u56FE\u4E0E\u5386\u53F2\u7248\u672C\u56DE\u9000">\u{1F58C}\uFE0F \u7CBE\u7ED8 / \u8499\u7248\u6539\u56FE</button>
                    <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-vector-vision-analyze" title="\u4F7F\u7528\u5F53\u524D\u591A\u6A21\u6001\u89C6\u89C9\u6A21\u578B\u81EA\u52A8\u8BC6\u522B\u5E95\u56FE\u4E0A\u7684\u5730\u6807\u3001\u8DEF\u7EBF\u4E0E\u63A2\u7D22\u533A\u57DF">\u2728 AI \u8BC6\u56FE\u81EA\u52A8\u6807\u6CE8</button>
                    <button type="button" class="mc-btn mc-btn-sm" id="btn-vector-edit-world" title="\u5728\u4E16\u754C\u5730\u56FE\u4E0A\u6DFB\u52A0/\u62D6\u62FD\u5730\u6807\u3001\u7F16\u8F91\u8DEF\u7EBF\u5E76\u9884\u89C8\u4FDD\u5B58">\u270F\uFE0F \u7F16\u8F91\u4E16\u754C\u5730\u56FE</button>
                    <button type="button" class="mc-btn mc-btn-sm" id="btn-vector-calibrate" title="\u5728\u5E95\u56FE\u4E0A\u76F4\u63A5\u62D6\u52A8\u6821\u51C6\u6BCF\u4E2A\u5730\u6807\u4F4D\u7F6E">\u{1F4CD} \u5FAE\u8C03\u5730\u6807\u4F4D\u7F6E</button>
                    <input type="file" id="input-vector-backdrop-file" accept="image/png,image/jpeg,image/webp" hidden />
                  </div>
                </div>
              </div>
              <div class="mc-draft-bar" id="virtual-world-draft-bar" hidden></div>
              <div class="mc-custom-edit-banner" id="custom-edit-banner">
                <span id="custom-edit-hint">\u270F\uFE0F \u5DE5\u574A\u7F16\u8F91\u6A21\u5F0F\uFF1A\u62D6\u62FD\u5730\u6807\u8C03\u6574\u5750\u6807\uFF0C\u6216\u70B9\u51FB\u4E24\u4E2A\u5730\u70B9\u8FDE\u7EBF</span>
                <button type="button" class="mc-btn mc-btn-sm" id="btn-exit-custom-edit" style="background: rgba(255,255,255,0.18); color: var(--mc-on-solid); border-color: rgba(255,255,255,0.4);">\u5B8C\u6210\u7F16\u8F91</button>
              </div>
              <svg class="mc-custom-world-svg" id="custom-world-svg" viewBox="0 0 960 620" role="img" aria-label="\u624B\u7ED8\u63D2\u753B\u77E2\u91CF\u4E16\u754C\u5730\u56FE"></svg>
              <div class="mc-vw-pin-popover" id="virtual-world-pin-popover" hidden role="dialog" aria-label="\u5730\u6807\u5C5E\u6027\u7F16\u8F91\u5668"></div>
              <div class="mc-custom-zoom-controls" aria-label="\u77E2\u91CF\u753B\u5E03\u7F29\u653E\u63A7\u5236">
                <span class="mc-custom-zoom-pct" id="custom-zoom-pct">100%</span>
                <button type="button" class="mc-ge-btn" id="btn-custom-zoom-in" title="\u653E\u5927\u624B\u7ED8\u5730\u56FE" aria-label="\u653E\u5927">\uFF0B</button>
                <button type="button" class="mc-ge-btn" id="btn-custom-zoom-out" title="\u7F29\u5C0F\u624B\u7ED8\u5730\u56FE" aria-label="\u7F29\u5C0F">\uFF0D</button>
                <button type="button" class="mc-ge-btn mc-ge-tilt-btn" id="btn-custom-zoom-reset" title="\u91CD\u7F6E\u624B\u7ED8\u5730\u56FE\u89C6\u89D2">\u91CD\u7F6E</button>
              </div>
            </div>`,scene:`          <div class="mc-scene-stage" id="scene-stage" data-solar="afternoon" data-indoor="indoor" data-art-fit="contain">
            <div class="mc-scene-backdrop" id="scene-backdrop" title="\u70B9\u51FB\u5168\u5C4F\u8D4F\u56FE"></div>
            <div class="mc-scene-grade" aria-hidden="true"></div>
            <canvas class="mc-backdrop-particles" id="scene-weather-canvas" aria-hidden="true"></canvas>

            <!-- \u4EA4\u4E92\u5F0F\u6784\u56FE\u88C1\u526A\u53C2\u8003\u7EBF\u5C42\uFF08\u4EC5\u5728\u300C\u94FA\u6EE1\u821E\u53F0 \u2192 \u8C03\u6574\u6784\u56FE\u300D\u65F6\u6FC0\u6D3B\uFF09 -->
            <div class="mc-scene-crop-overlay" id="scene-crop-overlay" hidden aria-label="\u62D6\u52A8\u753B\u9762\u8C03\u6574\u94FA\u6EE1\u7126\u70B9">
              <div class="mc-crop-thirds" aria-hidden="true"></div>
              <div class="mc-crop-crosshair" id="scene-crop-crosshair" aria-hidden="true"></div>
              <div class="mc-crop-drag-hint">\u270B \u62D6\u52A8\u753B\u9762\u5FAE\u8C03\u6784\u56FE\u7126\u70B9\uFF0C\u8BA9\u89D2\u8272\u4E0E\u5173\u952E\u573A\u666F\u5B8C\u6574\u5448\u73B0</div>
            </div>

            <div class="mc-scene-topbar">
              <div class="mc-scene-place-pill">
                <div class="mc-scene-place-name" id="scene-place-name">\u6B63\u5728\u8F7D\u5165\u573A\u666F\u2026</div>
                <div class="mc-scene-place-meta" id="scene-place-meta">
                  <span>\u540C\u6B65\u4E2D\u2026</span>
                </div>
              </div>
              <div class="mc-scene-top-tools">
                <div class="mc-scene-fit-seg" id="scene-art-fit-group" role="group" aria-label="\u753B\u5E45\u663E\u793A\u6A21\u5F0F" hidden>
                  <button type="button" class="mc-scene-fit-btn is-active" id="btn-scene-fit-contain" title="\u5B8C\u6574\u5C55\u793A\u6574\u5E45\u63D2\u753B\uFF0C\u642D\u914D\u67D4\u548C\u6C1B\u56F4\u886C\u5E95\uFF08\u9ED8\u8BA4\u4E0D\u88C1\u5207\uFF09">\u5B8C\u6574\u753B\u5E45</button>
                  <button type="button" class="mc-scene-fit-btn" id="btn-scene-fit-cover" title="\u94FA\u6EE1\u6574\u4E2A\u821E\u53F0\u89C6\u53E3\uFF08\u9ED8\u8BA4\u9EC4\u91D1\u4E0A\u4E09\u5206\u6784\u56FE\uFF09">\u94FA\u6EE1\u821E\u53F0</button>
                </div>
                <button type="button" class="mc-scene-glass-btn" id="btn-scene-crop-adjust" hidden title="\u62D6\u52A8\u753B\u9762\u8C03\u6574\u94FA\u6EE1\u7126\u70B9\u4E0E\u7F29\u653E\u6784\u56FE">
                  \u{1F3AF} \u8C03\u6574\u6784\u56FE
                </button>
                <button type="button" class="mc-scene-glass-btn" id="btn-scene-pure-art" hidden title="\u6DE1\u9690\u5168\u90E8\u754C\u9762\u60AC\u6D6E\u5C42\uFF0C\u65E0\u906E\u6321\u7EAF\u51C0\u8D4F\u56FE">
                  \u{1F441} \u7EAF\u51C0\u8D4F\u56FE
                </button>
                <div class="mc-scene-art-split" id="scene-art-split-pill">
                  <button type="button" class="mc-scene-glass-btn mc-scene-art-cta mc-scene-art-split-main" id="btn-scene-generate-art" title="\u4E00\u952E\u7ED8\u5236\u6216\u91CD\u65B0\u7ED8\u5236\u6B64\u523B\u573A\u666F\u63D2\u753B\uFF08\u5207\u6362\u63D2\u4EF6\u4E0D\u4E2D\u65AD\uFF09">
                    \u2728 <span class="mc-art-label-full">\u751F\u6210\u6B64\u523B\u573A\u666F\u56FE</span><span class="mc-art-label-short">\u7ED8\u666F</span>
                  </button>
                  <span class="mc-scene-art-split-divider" aria-hidden="true"></span>
                  <button
                    type="button"
                    class="mc-scene-glass-btn mc-scene-art-cta mc-scene-art-split-caret"
                    id="btn-scene-custom-art-trigger"
                    aria-haspopup="dialog"
                    aria-expanded="false"
                    aria-controls="scene-custom-art-popover"
                    title="\u5B9A\u5236\u91CD\u7ED8\u3001\u7F16\u56FE\u5FAE\u8C03\u4E0E\u63D0\u793A\u8BCD\u9884\u89C8"
                    aria-label="\u5C55\u5F00\u5B9A\u5236\u91CD\u7ED8\u9762\u677F"
                  >
                    <svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true">
                      <path d="M2.5 4.25L6 7.75L9.5 4.25" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
                    </svg>
                  </button>
                </div>
                <button type="button" class="mc-scene-glass-btn" id="btn-scene-mood-cycle" title="\u6253\u5F00\u795E\u6001\u4E0E\u5FC3\u60C5\u9762\u677F\uFF08\u5B9E\u65F6\u540C\u6B65 / 7 \u79CD\u795E\u6001 / \u81EA\u5B9A\u4E49\u8868\u60C5\uFF09">
                  \u2728 \u795E\u6001
                </button>
                <button type="button" class="mc-scene-glass-btn" id="btn-scene-indoor" hidden>
                  \u{1F3E0} \u8FDB\u5165\u7A7A\u95F4
                </button>
                <button type="button" class="mc-scene-glass-btn" id="btn-scene-open-album" title="\u6D4F\u89C8\u5386\u6B21\u73CD\u85CF\u7684\u573A\u666F\u63D2\u753B\u5E76\u4E00\u952E\u5BFC\u51FA\u590D\u53E4\u90AE\u6233\u660E\u4FE1\u7247">
                  \u{1F4EE} \u65C5\u9014\u624B\u8D26
                </button>
                <button type="button" class="mc-scene-glass-btn" id="btn-toggle-scene-drawer" aria-expanded="false">
                  \u{1F4D6} \u573A\u666F\u8BB0\u5F55
                </button>
              </div>
            </div>

            <div class="mc-scene-arc-ribbon-bar" id="scene-arc-ribbon-bar" hidden>
              <button type="button" class="mc-scene-arc-pill mc-scene-arc-ribbon" id="scene-story-arc-pill" hidden></button>
            </div>

            <!-- \u5B9A\u5236\u91CD\u7ED8\u4E0E\u7F16\u56FE\u5FAE\u8C03\u60AC\u6D6E\u9762\u677F\uFF08\u684C\u9762\u951A\u5B9A\u73BB\u7483 Popover / \u79FB\u52A8\u5E95\u90E8\u62BD\u5C49 Drawer\uFF09 -->
            <div class="mc-custom-art-backdrop" id="scene-custom-art-backdrop" hidden></div>
            <section
              class="mc-custom-art-popover"
              id="scene-custom-art-popover"
              role="dialog"
              aria-modal="false"
              aria-labelledby="custom-art-popover-title"
              hidden
            >
              <header class="mc-custom-art-head">
                <div class="mc-custom-art-head-copy">
                  <h3 class="mc-custom-art-title" id="custom-art-popover-title">\u2728 \u5B9A\u5236\u91CD\u7ED8\u6B64\u523B\u573A\u666F</h3>
                  <span class="mc-custom-art-scene-badge" id="custom-art-scene-badge">\u5F53\u524D\u573A\u666F</span>
                </div>
                <button type="button" class="mc-custom-art-close" id="btn-close-custom-art" aria-label="\u5173\u95ED\u5B9A\u5236\u91CD\u7ED8\u9762\u677F" title="\u5173\u95ED (Esc)">\u2715</button>
              </header>

              <div class="mc-custom-art-body">
                <div class="mc-custom-art-warning" id="scene-custom-art-warning-banner" role="alert" hidden></div>
                <div class="mc-scene-auto-art-pill" id="scene-auto-art-status-pill" hidden></div>

                <!-- 2 \u6863\u63D0\u793A\u8BCD\u7B56\u7565\u6A21\u5F0F -->
                <div class="mc-custom-art-group">
                  <span class="mc-custom-art-label">\u63D0\u793A\u8BCD\u6A21\u5F0F</span>
                  <div class="mc-custom-mode-seg" id="scene-custom-prompt-mode-seg" role="group" aria-label="\u63D0\u793A\u8BCD\u6A21\u5F0F">
                    <button type="button" class="mc-custom-mode-btn is-active" id="btn-prompt-mode-blend" data-prompt-mode="blend_scene" aria-pressed="true">
                      \u667A\u80FD\u878D\u5408\u573A\u666F
                    </button>
                    <button type="button" class="mc-custom-mode-btn" id="btn-prompt-mode-priority" data-prompt-mode="custom_priority" aria-pressed="false">
                      \u4EC5\u6309\u9700\u6C42\u91CD\u7ED8
                    </button>
                  </div>
                </div>

                <!-- \u81EA\u7136\u8BED\u8A00\u753B\u9762\u9700\u6C42 -->
                <div class="mc-custom-art-group">
                  <div class="mc-custom-art-label-row">
                    <label class="mc-custom-art-label" for="scene-custom-note">\u753B\u9762\u9700\u6C42\u63CF\u8FF0</label>
                    <span class="mc-custom-art-counter" id="scene-custom-note-count">0 / 500</span>
                  </div>
                  <textarea
                    class="mc-custom-art-textarea"
                    id="scene-custom-note"
                    rows="3"
                    maxlength="500"
                    placeholder="\u4F8B\u5982\uFF1A\u6362\u6210\u9EC4\u660F\u9006\u5149\u3001\u7A97\u5916\u98D8\u7EC6\u96EA\u3001\u955C\u5934\u62C9\u8FDC\u4E00\u70B9\u9732\u51FA\u6574\u67B6\u94A2\u7434\u2026"
                  ></textarea>
                  <div class="mc-custom-art-chips" id="scene-custom-art-chips" role="group" aria-label="\u5FEB\u6377\u6C1B\u56F4\u4E0E\u6784\u56FE\u6807\u7B7E">
                    <button type="button" class="mc-custom-chip" data-quick-chip="dusk_backlight" aria-pressed="false">\u9EC4\u660F\u9006\u5149</button>
                    <button type="button" class="mc-custom-chip" data-quick-chip="window_precip" aria-pressed="false">\u7A97\u5916\u98D8\u96EA/\u7EC6\u96E8</button>
                    <button type="button" class="mc-custom-chip" data-quick-chip="wide_distance" aria-pressed="false">\u62C9\u8FDC\u666F\u522B</button>
                    <button type="button" class="mc-custom-chip" data-quick-chip="close_up" aria-pressed="false">\u8FD1\u666F\u7279\u5199</button>
                    <button type="button" class="mc-custom-chip" data-quick-chip="warm_indoor" aria-pressed="false">\u6696\u9EC4\u5BA4\u5185\u5149</button>
                    <button type="button" class="mc-custom-chip" data-quick-chip="clean_comp" aria-pressed="false">\u7CBE\u7B80\u6784\u56FE</button>
                  </div>
                </div>

                <!-- \u751F\u6210\u6A21\u5F0F\u53CC\u6BB5\u5207\u6362 -->
                <div class="mc-custom-art-group">
                  <span class="mc-custom-art-label">\u91CD\u7ED8\u65B9\u5F0F</span>
                  <div class="mc-custom-mode-seg" id="scene-custom-mode-seg" role="group" aria-label="\u573A\u666F\u91CD\u7ED8\u65B9\u5F0F">
                    <button type="button" class="mc-custom-mode-btn is-active" id="btn-scene-mode-generate" data-scene-art-mode="generate" aria-pressed="true">
                      \u6309\u9700\u6C42\u91CD\u7ED8\uFF08\u6587\u751F\u56FE\uFF09
                    </button>
                    <button type="button" class="mc-custom-mode-btn" id="btn-scene-mode-edit" data-scene-art-mode="edit" aria-pressed="false">
                      \u57FA\u4E8E\u5F53\u524D\u56FE\u5FAE\u8C03\uFF08\u7F16\u56FE\uFF09
                    </button>
                  </div>
                  <p class="mc-custom-art-subnote" id="scene-custom-edit-hint">\u6B63\u5728\u68C0\u6D4B\u5F53\u524D\u751F\u56FE\u540E\u7AEF\u7684\u7F16\u56FE\u652F\u6301\u72B6\u6001\u2026</p>
                </div>

                <!-- \u753B\u5E45\u6BD4\u4F8B\u9009\u62E9 -->
                <div class="mc-custom-art-group">
                  <span class="mc-custom-art-label">\u753B\u5E45\u6BD4\u4F8B</span>
                  <div class="mc-custom-ratio-group" id="scene-custom-ratio-group" role="group" aria-label="\u753B\u9762\u6BD4\u4F8B">
                    <button type="button" class="mc-custom-ratio-btn is-active" data-art-ratio="16:9" aria-pressed="true">16:9</button>
                    <button type="button" class="mc-custom-ratio-btn" data-art-ratio="3:2" aria-pressed="false">3:2</button>
                    <button type="button" class="mc-custom-ratio-btn" data-art-ratio="4:3" aria-pressed="false">4:3</button>
                    <button type="button" class="mc-custom-ratio-btn" data-art-ratio="1:1" aria-pressed="false">1:1</button>
                    <button type="button" class="mc-custom-ratio-btn" data-art-ratio="3:4" aria-pressed="false">3:4</button>
                  </div>
                </div>

                <!-- \u6536\u5F55\u4E0E\u6DA6\u8272\u5F00\u5173 -->
                <div class="mc-custom-art-toggles">
                  <label class="mc-custom-toggle-row" for="scene-custom-save-album">
                    <input type="checkbox" class="mc-custom-toggle-cb" id="scene-custom-save-album" checked />
                    <span class="mc-custom-toggle-copy">
                      <strong>\u540C\u6B65\u6536\u5F55\u8FDB\u966A\u4F34\u300C\u4EA7\u51FA\u56FE\u5E93\u300D</strong>
                      <small id="scene-custom-save-album-hint">\u6BCF\u6B21\u5B9A\u5236\u91CD\u7ED8\u5747\u4EE5\u72EC\u7ACB\u7248\u672C\u6536\u5F55\uFF0C\u53EF\u5728\u966A\u4F34\u5C0F\u5C4B\u300C\u4EA7\u51FA\u56FE\u5E93\u300D\u68C0\u7D22</small>
                    </span>
                  </label>
                  <label class="mc-custom-toggle-row" for="scene-custom-llm-refine">
                    <input type="checkbox" class="mc-custom-toggle-cb" id="scene-custom-llm-refine" checked />
                    <span class="mc-custom-toggle-copy">
                      <strong>\u667A\u80FD\u6DA6\u8272\u4E2D\u6587\u753B\u9762\u9700\u6C42</strong>
                      <small id="scene-custom-llm-hint">\u81EA\u52A8\u5C06\u4E2D\u6587\u9700\u6C42\u8F6C\u8BD1\u4E3A\u7EAF\u51C0\u89C6\u89C9\u8BCD\uFF0C\u4E0D\u6CC4\u9732\u5143\u6307\u4EE4</small>
                    </span>
                  </label>
                  <!-- \u8054\u52A8\u966A\u4F34\u4E3B\u63D2\u4EF6\u65F6\u7684\u72EC\u7ACB\u751F\u56FE\u8DEF\u7EBF\u9009\u62E9\uFF08\u72EC\u7ACB\u6A21\u5F0F\u81EA\u52A8\u9690\u85CF\uFF09 -->
                  <div class="mc-custom-route-wrap" id="scene-custom-companion-route-wrap" hidden>
                    <div class="mc-custom-route-head">
                      <span class="mc-custom-art-label">\u966A\u4F34\u751F\u56FE\u8DEF\u7EBF</span>
                      <span class="mc-route-status-pill" id="scene-custom-route-pill"></span>
                    </div>
                    <div class="mc-custom-llm-inline-row mc-custom-route-row">
                      <select class="mc-custom-inline-select" id="scene-custom-companion-route" aria-label="\u672C\u6B21\u7ED8\u666F\u966A\u4F34\u751F\u56FE\u8DEF\u7EBF">
                        <option value="">\u8DDF\u968F\u5730\u56FE\u9ED8\u8BA4 / \u966A\u4F34\u5168\u5C40\u961F\u5217</option>
                      </select>
                      <button type="button" class="mc-custom-mini-btn" id="btn-scene-route-set-default" title="\u5C06\u5F53\u524D\u9009\u4E2D\u8DEF\u7EBF\u4FDD\u5B58\u4E3A\u966A\u4F34\u5730\u56FE\u9ED8\u8BA4\u751F\u56FE\u8DEF\u7EBF">\u8BBE\u4E3A\u9ED8\u8BA4</button>
                    </div>
                  </div>
                  <!-- \u5C31\u5730\u5207\u6362 T2I \u63D0\u793A\u8BCD\u6DA6\u8272\u6A21\u578B -->
                  <div class="mc-custom-llm-inline-row" id="scene-custom-llm-row-wrap">
                    <select class="mc-custom-inline-select" id="scene-custom-llm-provider" aria-label="\u573A\u666F\u63D0\u793A\u8BCD\u6DA6\u8272\u6A21\u578B">
                      <option value="">\u8DDF\u968F\u9ED8\u8BA4 / \u4EFB\u52A1\u8DEF\u7531</option>
                    </select>
                    <button type="button" class="mc-custom-mini-btn" id="btn-scene-llm-set-default" title="\u5C06\u5F53\u524D\u9009\u4E2D\u6A21\u578B\u4FDD\u5B58\u4E3A\u5730\u56FE\u9ED8\u8BA4\u573A\u666F\u63D0\u793A\u8BCD\u6A21\u578B">\u8BBE\u4E3A\u9ED8\u8BA4</button>
                    <button type="button" class="mc-custom-mini-btn is-link" id="btn-scene-llm-route-link" title="\u524D\u5F80\u300C\u8BBE\u7F6E \u2192 \u6A21\u578B\u914D\u7F6E\u300D\u67E5\u770B\u6216\u914D\u7F6E\u4EFB\u52A1\u6A21\u578B\u8DEF\u7531">\u2197 \u4EFB\u52A1\u6A21\u578B\u8DEF\u7531</button>
                  </div>
                </div>

                <div class="mc-custom-art-group mc-custom-negative">
                  <div class="mc-custom-art-label-row">
                    <label class="mc-custom-art-label" for="scene-custom-negative-prompt">\u8D1F\u5411\u63D0\u793A\u8BCD\uFF08UC / Negative Prompt\uFF0C\u53EF\u9009\uFF09</label>
                  </div>
                  <textarea
                    class="mc-custom-art-textarea mc-custom-art-mono"
                    id="scene-custom-negative-prompt"
                    rows="2"
                    maxlength="1200"
                    placeholder="\u53EF\u9009\uFF1Alowres, bad anatomy, bad hands, blurry, text, watermark..."
                  ></textarea>
                </div>

                <!-- \u53EF\u9009\u7559\u5F71\u5907\u6CE8 -->
                <div class="mc-custom-art-group">
                  <label class="mc-custom-art-label" for="scene-custom-caption">\u7559\u5F71\u5907\u6CE8\uFF08\u53EF\u9009\uFF09</label>
                  <input
                    type="text"
                    class="mc-custom-art-input"
                    id="scene-custom-caption"
                    maxlength="80"
                    placeholder="\u4F8B\u5982\uFF1A\u4E0B\u96EA\u7684\u9EC4\u660F\u4E00\u8D77\u542C\u7434\uFF08\u5199\u5165\u65C5\u9014\u624B\u8D26\u4E0E\u56FE\u5E93\u5907\u6CE8\uFF09"
                  />
                </div>

                <!-- \u9ED8\u8BA4\u6298\u53E0\uFF1A\u9AD8\u7EA7\u6700\u7EC8\u751F\u56FE\u63D0\u793A\u8BCD\u9884\u89C8\u4E0E\u5FAE\u8C03 -->
                <details class="mc-custom-art-advanced" id="scene-custom-prompt-details">
                  <summary class="mc-custom-art-adv-summary">
                    <span>\u9AD8\u7EA7\uFF1A\u67E5\u770B/\u5FAE\u8C03\u6700\u7EC8\u751F\u56FE\u63D0\u793A\u8BCD</span>
                    <span class="mc-custom-prompt-badge" id="scene-custom-prompt-badge">\u81EA\u52A8\u62FC\u63A5</span>
                  </summary>
                  <div class="mc-custom-art-adv-body">
                    <div class="mc-custom-art-adv-bar">
                      <button type="button" class="mc-custom-mini-btn" id="btn-refresh-prompt-preview">\u21BB \u5237\u65B0\u9884\u89C8</button>
                      <button type="button" class="mc-custom-mini-btn" id="btn-reset-prompt-override" hidden>\u6062\u590D\u81EA\u52A8\u62FC\u63A5</button>
                    </div>
                    <textarea
                      class="mc-custom-art-textarea mc-custom-art-mono"
                      id="scene-custom-prompt-override"
                      rows="4"
                      maxlength="2200"
                      placeholder="\u5C55\u5F00\u540E\u5C06\u81EA\u52A8\u52A0\u8F7D\u6700\u7EC8\u751F\u56FE\u63D0\u793A\u8BCD\uFF0C\u53EF\u76F4\u63A5\u5FAE\u8C03\u2026"
                    ></textarea>
                  </div>
                </details>
              </div>

              <footer class="mc-custom-art-foot">
                <p class="mc-custom-art-inline-msg" id="scene-custom-art-inline-msg" hidden></p>
                <div class="mc-custom-art-foot-row">
                  <span class="mc-custom-art-kbd-hint">Ctrl+Enter \u7ED8\u666F \xB7 Esc \u5173\u95ED</span>
                  <button type="button" class="mc-btn mc-btn-primary mc-custom-art-submit" id="btn-submit-custom-art">
                    \u2728 \u5F00\u59CB\u5B9A\u5236\u7ED8\u666F
                  </button>
                </div>
              </footer>
            </section>

            <!-- \u690D\u7269\u660E\u4FE1\u7247\u524D\u666F\uFF08\u672A\u751F\u56FE\u65F6\u5C55\u793A\u771F\u5B9E\u5934\u50CF\u660E\u4FE1\u7247\uFF0C\u751F\u6210 AI \u573A\u666F\u56FE\u540E\u5168\u5E45\u5C55\u793A\u753B\u4F5C\uFF09 -->
            <div class="mc-scene-character-layer" id="scene-character-layer"></div>

            <!-- \u7EAF\u51C0\u8D4F\u56FE\u6A21\u5F0F\u53F3\u4E0B\u8F7B\u5DE7\u9000\u51FA\u80F6\u56CA -->
            <div class="mc-scene-pure-exit" id="scene-pure-exit-pill" hidden>
              <button type="button" class="mc-scene-glass-btn" id="btn-scene-pure-lightbox" title="\u6253\u5F00\u9AD8\u6E05\u5168\u5C4F\u8D4F\u56FE\u706F\u7BB1\uFF08\u652F\u6301\u6EDA\u8F6E\u7F29\u653E\u4E0E\u4E0B\u8F7D\u539F\u56FE\uFF09">\u{1F50D} \u5927\u56FE</button>
              <button type="button" class="mc-scene-glass-btn is-active" id="btn-scene-pure-exit">\u2715 \u9000\u51FA\u8D4F\u56FE</button>
            </div>

            <!-- \u6784\u56FE\u88C1\u526A\u8C03\u8282\u6D6E\u6761 -->
            <div class="mc-scene-crop-bar" id="scene-crop-bar" hidden>
              <span class="mc-crop-readout" id="scene-crop-readout">\u7126\u70B9 50% \xB7 22% \xB7 1.00\xD7</span>
              <label class="mc-crop-zoom-wrap">
                <span>\u7F29\u653E</span>
                <input type="range" id="scene-crop-zoom-slider" min="1.0" max="1.6" step="0.02" value="1.0" />
              </label>
              <div class="mc-crop-bar-actions">
                <button type="button" class="mc-btn mc-btn-sm mc-btn-ghost" id="btn-scene-crop-reset">\u91CD\u7F6E\u9ED8\u8BA4</button>
                <button type="button" class="mc-btn mc-btn-sm" id="btn-scene-crop-cancel">\u53D6\u6D88</button>
                <button type="button" class="mc-btn mc-btn-sm mc-btn-primary" id="btn-scene-crop-save">\u{1F4BE} \u4FDD\u5B58\u6784\u56FE</button>
              </div>
            </div>

            <!-- \u5E95\u90E8\u8F7B\u76C8 Galgame \u78E8\u7802\u53D9\u4E8B\u6761 -->
            <div class="mc-vn-dialogue-dock">
              <div class="mc-vn-card">
                <div class="mc-vn-card-head">
                  <div class="mc-vn-speaker-group">
                    <span class="mc-vn-avatar" id="vn-speaker-avatar" aria-hidden="true">\u4F34</span>
                    <span class="mc-vn-name-pill" id="vn-speaker-name">\u4F60\u7684\u4F19\u4F34</span>
                    <button type="button" class="mc-badge mc-badge-accent mc-mood-pill-btn" id="vn-mood-pill" title="\u70B9\u51FB\u67E5\u770B\u5B9E\u65F6\u966A\u4F34\u5FC3\u60C5\u8BE6\u60C5">\u4E13\u6CE8</button>
                    <span class="mc-vn-presence-tag" id="vn-presence-status">\u6B63\u5728\u6084\u6084\u770B</span>
                    <span class="mc-chat-bind-badge" id="vn-chat-bind-badge" hidden>\u{1F517} \u5DF2\u81EA\u52A8\u7ED1\u5B9A\u79C1\u804A\u4F1A\u8BDD</span>
                  </div>
                  <div class="mc-action-row" style="margin-top: 0;">
                    <button type="button" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-vn-presence-cta">\u{1F6B6} \u8FC7\u53BB\u966A\u4F34</button>
                    <button type="button" class="mc-btn mc-btn-quiet mc-btn-sm" id="btn-scene-sync-qq" hidden title="\u53EA\u5C06\u5F53\u524D\u573A\u666F\u540C\u6B65\u5230\u79C1\u804A\uFF0C\u4E0D\u4F1A\u53D1\u9001\u804A\u5929\u6D88\u606F">\u{1F4AC} \u66F4\u65B0\u79C1\u804A\u573A\u666F</button>
                  </div>
                </div>
                <div class="mc-vn-reading">
                  <div class="mc-vn-speech" id="vn-speech-text">\u6B63\u5728\u52A0\u8F7D\u5F53\u524D\u573A\u666F\u6C1B\u56F4\u2026</div>
                  <button type="button" class="mc-btn mc-btn-quiet mc-btn-xs" id="btn-vn-expand" aria-controls="vn-speech-text" aria-expanded="false">\u5C55\u5F00</button>
                </div>
                <div class="mc-scene-window-micro-bar" id="scene-window-micro-bar" hidden aria-label="\u63A8\u7A97\u89C1\u5979\u6C1B\u56F4\u5FAE\u4E92\u52A8"></div>
              </div>
            </div>
          </div>

          <!-- \u4E25\u683C place_id \u9694\u79BB\u7684\u573A\u666F\u8BB0\u5F55\u53F3\u4FA7\u6ED1\u51FA\u62BD\u5C49\uFF08\u53E0\u5C42\u5C55\u5F00\uFF0C\u7EDD\u4E0D\u6324\u538B\u753B\u5E45\uFF09 -->
          <aside class="mc-scene-drawer is-collapsed" id="scene-drawer" aria-label="\u5F53\u524D\u5730\u70B9\u573A\u666F\u8BB0\u5F55">
            <div class="mc-scene-drawer-head">
              <h2 class="mc-card-title" id="scene-drawer-title">\u5F53\u524D\u5730\u70B9 \xB7 \u573A\u666F\u8BB0\u5F55</h2>
              <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" id="btn-close-scene-drawer" aria-label="\u6536\u8D77\u573A\u666F\u8BB0\u5F55">\u2715</button>
            </div>
            <div class="mc-scene-drawer-tabs" role="tablist">
              <button type="button" class="mc-scene-drawer-tab is-active" data-scene-tab="logs">\u573A\u666F\u8BB0\u5F55</button>
              <button type="button" class="mc-scene-drawer-tab" data-scene-tab="photos">\u5730\u70B9\u7167\u7247</button>
              <button type="button" class="mc-scene-drawer-tab" data-scene-tab="memories">\u8BB0\u5FC6\u80F6\u56CA</button>
            </div>
            <div class="mc-scene-drawer-body" id="scene-drawer-body"></div>
          </aside>`,workshop:`      <div class="mc-drawer-head">
        <div>
          <h2 class="mc-card-title"><span class="mc-ws-full">\u{1F6E0}\uFE0F \u4E16\u754C\u4E0E\u5BB6\u88C5\u5DE5\u574A</span><span class="mc-ws-short">\u4E16\u754C\u5DE5\u574A</span></h2>
          <p class="mc-hint">\u6D4F\u89C8\u6A21\u677F\u3001\u5E03\u7F6E\u623F\u95F4\u3001\u4FDD\u5B58\u6216\u5206\u4EAB\u65B9\u6848</p>
        </div>
        <div class="mc-ws-studio-tabs" role="tablist" aria-label="\u4E16\u754C\u4E0E\u5BB6\u88C5\u5DE5\u574A\u5206\u533A">
          <button type="button" class="mc-ws-studio-tab" role="tab" aria-selected="false" data-ws-studio-tab="saves"><span class="mc-ws-full">\u{1F4BE} \u6211\u7684\u65B9\u6848\u5B58\u6863</span><span class="mc-ws-short">\u5B58\u6863</span></button>
          <button type="button" class="mc-ws-studio-tab is-active" role="tab" aria-selected="true" data-ws-studio-tab="templates"><span class="mc-ws-full">\u{1F3A8} \u4E16\u754C\u6A21\u677F\u753B\u5ECA</span><span class="mc-ws-short">\u6A21\u677F</span></button>
          <button type="button" class="mc-ws-studio-tab" role="tab" aria-selected="false" data-ws-studio-tab="builder"><span class="mc-ws-full">\u{1F3E0} \u6237\u578B\u4E0E\u8F6F\u88C5\u5DE5\u574A</span><span class="mc-ws-short">\u5E03\u7F6E</span></button>
          <button type="button" class="mc-ws-studio-tab" role="tab" aria-selected="false" data-ws-studio-tab="sharing"><span class="mc-ws-full">\u{1F4E6} \u5206\u4EAB\u4E0E\u5BFC\u5165</span><span class="mc-ws-short">\u5206\u4EAB</span></button>
        </div>
        <div class="mc-ws-actions">
          <button type="button" class="mc-btn mc-btn-sm mc-btn-quiet" id="btn-workshop-open-skills" title="\u67E5\u770B\u5E76\u6309\u9700\u5F00\u5173\u5185\u7F6E\u5730\u56FE\u5BF9\u8BDD\u6280\u80FD\u5DE5\u5177"><span class="mc-ws-full">\u{1F9E9} \u5185\u7F6E\u6280\u80FD</span><span class="mc-ws-short">\u6280\u80FD</span></button>
          <button type="button" class="mc-btn mc-btn-sm" id="btn-close-workshop" aria-label="\u5173\u95ED\u4E16\u754C\u4E0E\u5BB6\u88C5\u5DE5\u574A">\u2715<span class="mc-ws-full">\u8FD4\u56DE\u5730\u56FE</span></button>
        </div>
      </div>
      <div class="mc-drawer-body">
        <!-- \u5206\u533A 1\uFF1A\u6211\u7684\u65B9\u6848\u5B58\u6863 + \u5386\u53F2\u56DE\u6863\u65F6\u95F4\u8F74 -->
        <div class="mc-ws-pane" data-ws-studio-pane="saves" hidden>
          <section class="mc-card">
            <div class="mc-card-head">
              <h3 class="mc-card-title">\u{1F4BE} \u4FDD\u5B58\u5F53\u524D\u4E16\u754C\u7684\u5FEB\u7167</h3>
              <button type="button" class="mc-btn mc-btn-xs" id="btn-ws-refresh-snapshots">\u21BB \u5237\u65B0\u5217\u8868</button>
            </div>
            <form id="ws-save-slot-form" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
              <input type="text" class="mc-input" id="ws-save-slot-name" aria-label="\u65B9\u6848\u540D\u79F0" maxlength="120" placeholder="\u7ED9\u5F53\u524D\u65B9\u6848\u8D77\u4E2A\u540D\u5B57\uFF08\u4F8B\u5982\uFF1A\u51AC\u65E5\u6696\u91D1\u516C\u5BD3\uFF09" style="flex:1 1 220px;" />
              <input type="text" class="mc-input" id="ws-save-slot-note" aria-label="\u65B9\u6848\u5907\u6CE8" maxlength="400" placeholder="\u5907\u6CE8\uFF08\u53EF\u9009\uFF0C\u8BB0\u5F55\u6B64\u523B\u5E03\u7F6E\u4E0E\u5730\u70B9\uFF09" style="flex:1 1 220px;" />
              <button type="submit" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-ws-save-slot">\u{1F4BE} \u4FDD\u5B58\u5F53\u524D\u65B9\u6848</button>
            </form>
          </section>

          <section class="mc-card">
            <div class="mc-card-head">
              <h3 class="mc-card-title">\u{1F5C2}\uFE0F \u5DF2\u4FDD\u5B58\u7684\u65B9\u6848</h3>
              <span class="mc-badge mc-badge-ok">\u5B8C\u6574\u4FDD\u7559\u623F\u95F4\u4E0E\u4F4D\u7F6E</span>
            </div>
            <div class="mc-ws-slot-grid" id="ws-manual-slots-grid"></div>
          </section>

          <section class="mc-card">
            <div class="mc-card-head">
              <h3 class="mc-card-title">\u23EA \u5386\u53F2\u56DE\u6863\u70B9\uFF08\u53D8\u66F4\u524D\u81EA\u52A8\u7559\u5B58\u7684\u8FD1\u671F\u5FEB\u7167\uFF09</h3>
              <span class="mc-badge">\u6062\u590D\u524D\u81EA\u52A8\u4FDD\u5B58</span>
            </div>
            <div class="mc-ws-slot-grid" id="ws-auto-rollback-grid"></div>
          </section>
        </div>

        <!-- \u5206\u533A 2\uFF1A\u4E16\u754C\u6A21\u677F\u753B\u5ECA\uFF08\u5DE6\uFF1A\u6A21\u677F\u7F51\u683C + \u4EBA\u8BBE\u751F\u6210\uFF1B\u53F3\uFF1A\u53EA\u8BFB\u5B9E\u65F6\u6C99\u76D2\u9884\u89C8\uFF09 -->
        <div class="mc-ws-pane" data-ws-studio-pane="templates">
          <div class="mc-ws-gallery-split">
            <div style="display:flex;flex-direction:column;gap:16px;">
              <section class="mc-card">
                <div class="mc-card-head">
                  <h3 class="mc-card-title">\u{1F3A8} 7 \u5957\u901A\u7528\u4E16\u754C\u6A21\u677F\u753B\u5ECA</h3>
                  <span class="mc-badge mc-badge-ok">\u53EA\u8BFB\u9884\u89C8</span>
                </div>
                <p class="mc-hint">\u9009\u62E9\u4E00\u5957\u6A21\u677F\uFF0C\u9884\u89C8\u540E\u518D\u51B3\u5B9A\u65B0\u5EFA\u65B9\u6848\u3001\u66F4\u65B0\u6237\u578B\u6216\u5207\u6362\u4E16\u754C\u3002</p>
                <div class="mc-template-grid" id="workshop-template-grid"></div>
              </section>

              <section class="mc-card">
                <div class="mc-card-head">
                  <h3 class="mc-card-title">\u2728 \u4E00\u952E\u6309\u4EBA\u8BBE\u751F\u6210\u4E13\u5C5E\u4E16\u754C</h3>
                  <span class="mc-badge">\u751F\u6210\u524D\u81EA\u52A8\u7559\u56DE\u6863\u70B9</span>
                </div>
                <p class="mc-hint" id="persona-gen-connected-hint">\u8F93\u5165\u4F19\u4F34\u7684\u6027\u683C\u3001\u5C45\u4F4F\u57CE\u5E02\u6216\u7406\u60F3\u4E16\u754C\u63CF\u8FF0\uFF0C\u81EA\u52A8\u751F\u6210\u4E13\u5C5E\u5730\u6807\u3001\u5BA4\u5185\u6237\u578B\u4E0E\u8DEF\u7EBF\u3002</p>
                <form class="mc-persona-gen-box" id="persona-world-form" style="margin-top: 8px;">
                  <textarea class="mc-textarea" id="persona-world-input" aria-label="\u4E16\u754C\u4E0E\u4F19\u4F34\u63CF\u8FF0" placeholder="\u4F8B\u5982\uFF1A\u559C\u6B22\u770B\u6D77\u4E0E\u753B\u63D2\u753B\u7684\u6E29\u67D4\u4F19\u4F34\uFF0C\u4F4F\u5728\u5E26\u843D\u5730\u7A97\u753B\u5BA4\u548C\u89C2\u666F\u9732\u53F0\u7684\u6D77\u8FB9\u6728\u5C4B\uFF0C\u9644\u8FD1\u6709\u8001\u4E66\u5E97\u3001\u706F\u5854\u6B65\u9053\u4E0E\u624B\u4F5C\u5496\u5561\u9986\u2026\uFF08\u82E5\u5DF2\u8FDE\u63A5\u966A\u4F34\u63D2\u4EF6\u53EF\u7559\u7A7A\u81EA\u52A8\u8BFB\u53D6\u4EBA\u8BBE\uFF09"></textarea>
                  <div class="mc-persona-status-row">
                    <select class="mc-select" id="persona-world-mode" aria-label="\u4E16\u754C\u98CE\u683C">
                      <option value="">\u81EA\u52A8\u5224\u65AD\u4E16\u754C\u98CE\u683C</option>
                      <option value="real">\u771F\u5B9E\u5730\u7403\u5750\u6807\u4E16\u754C</option>
                      <option value="custom">\u624B\u7ED8\u63D2\u753B\u67B6\u7A7A\u4E16\u754C</option>
                    </select>
                    <button type="submit" class="mc-btn mc-btn-primary mc-btn-sm" id="btn-generate-from-persona">\u2728 \u4E00\u952E\u751F\u6210\u4E13\u5C5E\u4E16\u754C</button>
                  </div>
                </form>
              </section>
            </div>

            <aside class="mc-ws-sandbox-pane" id="ws-template-sandbox-pane" aria-label="\u4E16\u754C\u6A21\u677F\u53EA\u8BFB\u6C99\u76D2\u9884\u89C8">
              <p class="mc-hint">\u9009\u62E9\u6A21\u677F\u540E\uFF0C\u53EF\u5728\u8FD9\u91CC\u67E5\u770B\u5730\u56FE\u3001\u5730\u6807\u548C\u623F\u95F4\u3002</p>
            </aside>
          </div>
        </div>

        <!-- \u5206\u533A 3\uFF1A\u6237\u578B\u4E0E\u8F6F\u88C5\u5DE5\u574A\uFF08\u4E16\u754C\u5207\u6362 / \u719F\u77E5\u5EA6 / \u591A\u697C\u5C42\u5BA4\u5185\u7F16\u8F91 / \u5730\u6807\u7BA1\u7406\uFF09 -->
        <div class="mc-ws-pane" data-ws-studio-pane="builder" hidden>
          <div class="mc-ws-studio-grid-2">
            <div style="display:flex;flex-direction:column;gap:16px;">
              <section class="mc-card" id="workshop-indoor-studio-card">
                <div class="mc-card-head">
                  <h3 class="mc-card-title">\u591A\u697C\u5C42\u3001\u5730\u677F\u6750\u8D28\u4E0E\u667A\u80FD\u8F6F\u88C5</h3>
                  <span class="mc-badge mc-badge-ok">\u5B9E\u65F6\u751F\u6548</span>
                </div>
                <div id="workshop-indoor-studio-host"></div>
              </section>

              <section class="mc-card" id="workshop-familiarity-card">
                <div id="workshop-familiarity-host"></div>
              </section>

              <section class="mc-card">
                <div class="mc-card-head">
                  <h3 class="mc-card-title">\u{1F30D} \u5DF2\u8F7D\u5165\u4E16\u754C\u5217\u8868\u4E0E\u5FEB\u6377\u5DE5\u5177</h3>
                </div>
                <div class="mc-field">
                  <label class="mc-label" for="workshop-world-select">\u5F53\u524D\u6FC0\u6D3B\u4E16\u754C</label>
                  <select class="mc-select" id="workshop-world-select"></select>
                </div>
                <div class="mc-action-row">
                  <button type="button" class="mc-btn mc-btn-sm" id="btn-open-ai-builder">\u{1FA84} \u5FEB\u901F\u5BF9\u8BDD\u5EFA\u4E16\u754C</button>
                  <button type="button" class="mc-btn mc-btn-sm" id="btn-open-preview-gate">\u{1F4F1} \u624B\u673A\u89C6\u56FE\u9884\u89C8</button>
                </div>
              </section>

              <section class="mc-card">
                <div class="mc-card-head">
                  <h3 class="mc-card-title">\u{1F4D0} \u5730\u56FE\u5730\u6807\u62D6\u62FD\u4E0E\u8DEF\u7EBF\u7F16\u8F91</h3>
                </div>
                <p class="mc-hint" style="margin-bottom: 8px;">\u5F00\u542F\u540E\u53EF\u5728\u5F53\u524D\u5730\u56FE\uFF08\u771F\u5B9E 3D/\u536B\u661F/\u624B\u7ED8\uFF09\u76F4\u63A5\u62D6\u62FD\u5730\u6807\u4E0E\u5C45\u6240\u8C03\u6574\u4F4D\u7F6E\uFF0C\u6216\u5728\u624B\u7ED8\u5730\u56FE\u70B9\u51FB\u4E24\u4E2A\u5730\u70B9\u8FDE\u7EBF\u3002</p>
                <div class="mc-action-row" style="margin-top: 0;">
                  <button type="button" class="mc-btn mc-btn-sm" id="btn-toggle-drag-edit">\u270B \u5F00\u542F\u62D6\u62FD\u7F16\u8F91</button>
                  <button type="button" class="mc-btn mc-btn-sm" id="btn-toggle-connect-mode">\u{1F517} \u8FDE\u63A5\u8DEF\u7EBF\u6A21\u5F0F</button>
                </div>
              </section>
            </div>

            <div style="display:flex;flex-direction:column;gap:16px;">
              <section class="mc-card">
                <div class="mc-card-head">
                  <h3 class="mc-card-title">\u{1F50E} \u641C\u7D22\u5730\u6807\u4E0E\u5730\u5740</h3>
                </div>
                <form id="poi-search-form" style="display: flex; gap: 6px;">
                  <input type="text" class="mc-input" id="poi-search-input" aria-label="\u641C\u7D22\u5730\u6807\u4E0E\u5730\u5740" placeholder="\u641C\u7D22\u57CE\u5E02\u3001\u5496\u5561\u9986\u3001\u516C\u56ED\u6216\u4E66\u5E97\u2026" />
                  <button type="submit" class="mc-btn mc-btn-sm">\u641C\u7D22</button>
                </form>
                <div class="mc-dest-list" id="poi-search-results" style="margin-top: 8px;"></div>
              </section>

              <section class="mc-card">
                <div class="mc-card-head">
                  <h3 class="mc-card-title">\u{1F4CD} \u65B0\u589E / \u7F16\u8F91\u5730\u70B9</h3>
                  <button type="button" class="mc-btn mc-btn-ghost mc-btn-sm" id="btn-reset-place-form">\u6E05\u7A7A</button>
                </div>
                <form id="workshop-place-form" style="display: flex; flex-direction: column; gap: 8px;">
                  <input type="hidden" id="place-form-id" />
                  <strong id="place-form-target"></strong>
                  <span class="mc-hint" role="status" id="place-form-status"></span>
                  <div class="mc-field">
                    <label class="mc-label" for="place-form-name">\u5730\u70B9\u540D\u79F0</label>
                    <input type="text" class="mc-input" id="place-form-name" required placeholder="\u4F8B\u5982\uFF1A\u6D77\u98CE\u65E7\u4E66\u5E97" />
                  </div>
                  <div class="mc-grid-2">
                    <div class="mc-field">
                      <label class="mc-label" for="place-form-city">\u6240\u5C5E\u57CE\u5E02 / \u533A\u57DF</label>
                      <input type="text" class="mc-input" id="place-form-city" placeholder="\u6668\u5149\u6D77\u6EE8\u57CE" />
                    </div>
                    <div class="mc-field">
                      <label class="mc-label" for="place-form-kind">\u5730\u6807\u7C7B\u522B</label>
                      <select class="mc-select" id="place-form-kind">
                        <option value="landmark">\u5730\u6807</option>
                        <option value="home">\u4F4F\u6240 / \u5BD3\u6240</option>
                        <option value="studio">\u753B\u5BA4 / \u5DE5\u4F5C\u5BA4</option>
                        <option value="cafe">\u5496\u5561\u9986</option>
                        <option value="teahouse">\u8336\u5BA4</option>
                        <option value="park">\u516C\u56ED / \u82B1\u56ED</option>
                        <option value="bookstore">\u4E66\u5E97 / \u56FE\u4E66\u9986</option>
                        <option value="station">\u8F66\u7AD9</option>
                        <option value="airport">\u673A\u573A</option>
                        <option value="hotel">\u65C5\u820D / \u9152\u5E97</option>
                      </select>
                    </div>
                  </div>
                  <div class="mc-grid-2">
                    <div class="mc-field">
                      <label class="mc-label" for="place-form-lat">\u7EAC\u5EA6 / \u753B\u5E03 X</label>
                      <input type="number" step="any" class="mc-input" id="place-form-lat" placeholder="36.067" />
                    </div>
                    <div class="mc-field">
                      <label class="mc-label" for="place-form-lng">\u7ECF\u5EA6 / \u753B\u5E03 Y</label>
                      <input type="number" step="any" class="mc-input" id="place-form-lng" placeholder="120.383" />
                    </div>
                  </div>
                  <div class="mc-field">
                    <label class="mc-label" for="place-form-summary">\u5730\u70B9\u7B80\u4ECB</label>
                    <textarea class="mc-textarea" id="place-form-summary" placeholder="\u63CF\u8FF0\u8FD9\u91CC\u7684\u73AF\u5883\u6C1B\u56F4\u4E0E\u6545\u4E8B\u8BB0\u5FC6\u2026"></textarea>
                  </div>
                  <div class="mc-action-row" style="margin-top: 2px;">
                    <button type="submit" class="mc-btn mc-btn-primary mc-btn-sm">\u4FDD\u5B58\u5730\u70B9</button>
                    <button type="button" class="mc-btn mc-btn-danger mc-btn-sm" id="btn-delete-place" hidden>\u5220\u9664\u5730\u70B9</button>
                  </div>
                </form>
              </section>

              <section class="mc-card">
                <div class="mc-card-head">
                  <h3 class="mc-card-title">\u{1F4CB} \u4E16\u754C\u5730\u70B9\u6E05\u5355</h3>
                  <div style="display:flex;align-items:center;gap:6px;">
                    <button type="button" class="mc-btn mc-btn-xs" id="btn-calibrate-world-places" title="\u4F7F\u7528\u9AD8\u5FB7/\u5728\u7EBF\u5730\u7406\u7F16\u7801\u81EA\u52A8\u6821\u51C6\u5F53\u524D\u771F\u5B9E\u4E16\u754C\u5168\u90E8\u5730\u6807\u7684\u7ECF\u7EAC\u5EA6">\u{1F4E1} \u9AD8\u5FB7\u6821\u51C6\u5750\u6807</button>
                    <span class="mc-badge" id="workshop-place-count">0 \u5904</span>
                  </div>
                </div>
                <div class="mc-dest-list" id="workshop-place-list"></div>
              </section>
            </div>
          </div>
        </div>
        <div class="mc-ws-pane" data-ws-studio-pane="sharing" hidden>
          <section class="mc-card mc-transfer-card">
            <h3 class="mc-card-title">\u5206\u4EAB\u4E16\u754C\u6A21\u677F</h3>
            <p class="mc-hint">\u5148\u9009\u5730\u70B9\uFF0C\u518D\u9884\u89C8\u3002\u9ED8\u8BA4\u9690\u85CF\u540D\u79F0\uFF0C\u4E0D\u542B\u771F\u5B9E\u5750\u6807\u548C\u79C1\u4EBA\u8BB0\u5F55\u3002</p>
            <div class="mc-transfer-options">
              <button type="button" class="mc-btn" id="btn-export-world-json">\u4EC5\u5B58\u5E03\u5C40</button>
              <button type="button" class="mc-btn mc-btn-primary" id="btn-export-worldpack">\u53EF\u9009\u5E95\u56FE</button>
            </div>
          </section>
          <section class="mc-card mc-transfer-card">
            <h3 class="mc-card-title">\u5BFC\u5165\u4E16\u754C\u526F\u672C</h3>
            <p class="mc-hint">\u786E\u8BA4\u540E\u8FDB\u5165\u65B0\u4E16\u754C\uFF0C\u539F\u4E16\u754C\u81EA\u52A8\u4FDD\u7559\u3002</p>
            <div class="mc-transfer-options">
              <label class="mc-btn mc-transfer-file">
                \u4E16\u754C\u6587\u4EF6
                <input type="file" id="input-import-world-json" accept=".json,application/json" />
              </label>
              <label class="mc-btn mc-transfer-file">
                \u538B\u7F29\u5305
                <input type="file" id="input-import-worldpack" accept=".zip,.worldpack.zip" />
              </label>
            </div>
          </section>
          <details class="mc-transfer-help">
            <summary>\u600E\u6837\u5907\u4EFD\u6211\u7684\u5B58\u6863\uFF1F</summary>
            <p>\u5B8C\u6574\u5907\u4EFD\u542B\u79C1\u4EBA\u8BB0\u5F55\u3001\u7167\u7247\u548C\u5E03\u5C40\u3002\u8BF7\u5728\u5730\u56FE\u6240\u5728\u8BBE\u5907\u4E0A\u505C\u6B62\u670D\u52A1\uFF0C\u518D\u6309\u63D2\u4EF6\u8BF4\u660E\u4E2D\u7684\u300C\u79C1\u4EBA\u5907\u4EFD\u300D\u6B65\u9AA4\u5907\u4EFD\u5E76\u6821\u9A8C\u3002\u8BF7\u59A5\u5584\u4FDD\u7BA1\uFF0C\u52FF\u4F5C\u4E3A\u6A21\u677F\u5206\u4EAB\u3002</p>
          </details>
        </div>
      </div>`});var c={"lazy-views-markup.js":t};function o(n){return c[n]}export{c as MODULES,o as getModule};
