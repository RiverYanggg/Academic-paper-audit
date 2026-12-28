// New Audit Submission view (#/new): Drag-drop PDF upload + Benchmark quick-pick + Multi-harness config.
import { api, busy, loadEnv, toast } from './api.js';
import { topbar } from './chrome.js';
import { HARNESS_LABEL, fmtBytes, h, render, set } from './dom.js';

const MAX_BYTES = 80 * 1024 * 1024;

export async function submitView() {
  const nav = topbar('new');
  const root = h('main.page');
  render(nav, root);

  let sourceTab = 'upload'; // 'upload' | 'benchmark'
  let file = null;
  let benchmarks = [];
  let benchQuery = '';
  let benchGroup = '';
  let selectedBench = null;
  let usePrecomputed = false;

  let mode = 'full'; // 'full' | 'program_only' | 'citation_only'
  let harness = '';
  let model = '';
  let online = true;
  let customTitle = '';
  let envInfo = null;

  set(root,
    h('h1', { style: 'margin-bottom:1.1rem' }, '新建论文核查'),
    h('div.card', { style: 'padding:1.4rem' }, h('div.skel', { style: 'height:140px' }))
  );

  try {
    const [e, b] = await Promise.all([
      loadEnv(true).catch(() => ({ harnesses: [] })),
      api('/benchmarks').catch(() => ({ samples: [] })),
    ]);
    envInfo = e || { harnesses: [] };
    benchmarks = Array.isArray(b) ? b : (b.samples || []);
    const aiHarnesses = (envInfo.harnesses || []).filter(x => x.id !== 'program_only');
    const firstAvail = aiHarnesses.find(x => x.id === envInfo.default_harness && x.available)
      || aiHarnesses.find(x => x.available)
      || aiHarnesses[0];
    harness = firstAvail?.id || 'codex';
    model = firstAvail?.default_model || '';
  } catch (err) {
    toast(err.message, true);
  }

  const aiHarnesses = () => (envInfo?.harnesses || []).filter(x => x.id !== 'program_only');
  const selectedHarnessObj = () => aiHarnesses().find(x => x.id === harness);

  const canSubmit = () => {
    const hasSrc = sourceTab === 'upload' ? !!file : !!selectedBench;
    if (!hasSrc) return false;
    if (sourceTab === 'benchmark' && usePrecomputed && selectedBench?.has_precomputed) return true;
    if (mode === 'full') {
      const ho = selectedHarnessObj();
      return ho ? !!ho.available : true;
    }
    return true;
  };

  const doSubmit = async btn => {
    await busy(btn, async () => {
      if (sourceTab === 'upload' && !file) throw new Error('请先选择要上传的 PDF 文件');
      if (sourceTab === 'benchmark' && !selectedBench) throw new Error('请先从右侧评测集或样例中选择一篇论文');

      const fd = new FormData();
      if (sourceTab === 'upload') {
        fd.append('file', file);
      } else {
        fd.append('benchmark_id', selectedBench.id);
        if (usePrecomputed && selectedBench.has_precomputed) {
          fd.append('use_precomputed', '1');
        }
      }
      const effMode = (sourceTab === 'benchmark' && usePrecomputed) ? 'full' : mode;
      fd.append('mode', effMode);
      fd.append('harness', effMode === 'full' ? (harness || 'codex') : 'program_only');
      if (effMode === 'full' && model.trim()) fd.append('model', model.trim());
      fd.append('online', (effMode === 'citation_only' || online) ? '1' : '0');
      if (customTitle.trim()) fd.append('title', customTitle.trim());

      const r = await api('/jobs', fd);
      toast(usePrecomputed && sourceTab === 'benchmark' ? '已导入预计算报告' : '核查任务已提交');
      location.hash = '#/jobs/' + encodeURIComponent(r.id);
    });
  };

  const quickImportBenchmark = async (sample, btn) => {
    await busy(btn, async () => {
      const fd = new FormData();
      fd.append('benchmark_id', sample.id);
      fd.append('use_precomputed', '1');
      fd.append('mode', 'full');
      fd.append('harness', 'program_only');
      fd.append('online', '0');
      const r = await api('/jobs', fd);
      toast(`已导入 ${sample.id} 预计算报告`);
      location.hash = '#/jobs/' + encodeURIComponent(r.id);
    });
  };

  const renderDropzone = () => {
    const inp = h('input', { type: 'file', accept: 'application/pdf,.pdf' });
    const zone = h('label.dropzone' + (file ? '.has' : ''), inp);
    const acceptFile = f => {
      if (!f) return;
      if (!/\.pdf$/i.test(f.name) && f.type !== 'application/pdf') {
        toast('仅支持 PDF 格式文件 (.pdf)', true);
        return;
      }
      if (f.size > MAX_BYTES) {
        toast('PDF 超过 80 MB 上限，请压缩图片后再上传', true);
        return;
      }
      file = f;
      paint();
    };
    inp.onchange = () => acceptFile(inp.files?.[0]);
    zone.ondragover = e => { e.preventDefault(); zone.classList.add('over'); };
    zone.ondragleave = () => zone.classList.remove('over');
    zone.ondrop = e => { e.preventDefault(); zone.classList.remove('over'); acceptFile(e.dataTransfer?.files?.[0]); };

    if (file) {
      zone.append(
        h('div.row',
          h('div.grow',
            h('div.row', { style: 'gap:.4rem' }, h('b', file.name), h('span.badge.ok', '已选择')),
            h('div.sub.small.num', { style: 'margin-top:.2rem' }, fmtBytes(file.size))),
          h('span.linkbtn', '更换文件'))
      );
    } else {
      zone.append(
        h('div',
          h('h2', { style: 'margin-bottom:.35rem' }, '拖拽论文 PDF 到此处'),
          h('p.sub.small', '或点击选择本地文件 · 支持 LaTeX / Word 导出及扫描件 · 最大 80 MB'))
      );
    }
    return zone;
  };

  const fmtVer = v => {
    const s = String(v || '').trim();
    if (!s) return '';
    return (/^\d/.test(s) ? 'v' + s : s).slice(0, 26);
  };

  let benchListEl = null;
  const paintBenchList = () => {
    if (!benchListEl) return;
    const kw = benchQuery.trim().toLowerCase();
    const list = benchmarks.filter(x => {
      if (benchGroup && x.group !== benchGroup) return false;
      if (!kw) return true;
      return [x.id, x.title, x.filename, x.group].some(v => String(v || '').toLowerCase().includes(kw));
    });
    set(benchListEl,
      list.length === 0
        ? h('div.empty', { style: 'padding:1.8rem' }, h('p.sub.small', '没有匹配的样例或论文'))
        : list.slice(0, 150).map(item => {
            const sel = selectedBench?.id === item.id;
            return h('div.bench-item' + (sel ? '.sel' : ''), {
              onclick: () => {
                selectedBench = item;
                if (!item.has_precomputed) usePrecomputed = false;
                paint();
              },
            },
              h('div.grow', { style: 'min-width:0' },
                h('div.row.wrap', { style: 'gap:.35rem' },
                  h('b.mono', item.id),
                  item.group && h('span.badge.muted', item.group),
                  item.has_precomputed && h('span.badge.info', '含预计算报告')),
                h('div.small', { style: 'margin-top:.15rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap' }, item.title || item.filename || item.id),
                h('div.faint.xs.num', `${item.pages ? item.pages + ' 页 · ' : ''}${fmtBytes(item.size_bytes)}`)),
              item.has_precomputed && h('button.btn.soft.xs', {
                type: 'button',
                title: '直接导入已有导出报告，无需等待运行',
                onclick: e => { e.stopPropagation(); quickImportBenchmark(item, e.target); },
              }, '直接查看')
            );
          })
    );
  };

  const renderBenchmarkPicker = () => {
    const groups = [...new Set(benchmarks.map(x => x.group).filter(Boolean))];
    benchListEl = benchmarks.length > 0 ? h('div.bench-list') : null;
    if (benchListEl) paintBenchList();

    return h('div.col', { style: 'gap:.55rem' },
      h('div.row.wrap',
        h('input', {
          type: 'search',
          dataset: { k: 'bench-q' },
          value: benchQuery,
          placeholder: `搜索 ${benchmarks.length} 篇评测论文或合成样例 (如 sample / P057 / P083)…`,
          'aria-label': '搜索评测集论文',
          style: 'flex:1 1 200px',
          oninput: e => { benchQuery = e.target.value; paintBenchList(); },
        }),
        groups.length > 0 && h('select', {
          style: 'width:auto',
          'aria-label': '按分组筛选',
          value: benchGroup,
          onchange: e => { benchGroup = e.target.value; paintBenchList(); },
        },
          h('option', { value: '' }, `全部分组 (${benchmarks.length})`),
          groups.map(g => h('option', { value: g, selected: benchGroup === g }, g)))
      ),
      benchmarks.length === 0
        ? h('div.note', '未检测到本地评测集，请使用左侧上传 PDF。')
        : benchListEl,
      selectedBench && h('div.note.ok',
        h('div.row.wrap',
          h('span.grow', `已选中：${selectedBench.id}${selectedBench.title ? ' — ' + selectedBench.title : ''}`),
          selectedBench.has_precomputed && h('label.check.small', { style: 'align-items:center' },
            h('input', {
              type: 'checkbox',
              style: 'margin:0',
              checked: usePrecomputed,
              onchange: e => { usePrecomputed = e.target.checked; paint(); },
            }),
            '直接导入预计算结果（秒开）')))
    );
  };

  const paint = () => {
    const isPrecomp = sourceTab === 'benchmark' && usePrecomputed && selectedBench?.has_precomputed;
    const hList = aiHarnesses();
    const curH = selectedHarnessObj();
    const submitBtn = h('button.btn.pri', {
      type: 'button',
      disabled: !canSubmit(),
      onclick: e => doSubmit(e.target),
    }, isPrecomp ? '导入预计算报告' : mode === 'full' ? `开始核查 (${HARNESS_LABEL[harness] || harness})` : mode === 'citation_only' ? '开始书目核验' : (online ? '开始程序扫描' : '开始离线程序扫描'));

    set(root,
      h('div.row.wrap', { style: 'margin-bottom:1.15rem' },
        h('a.btn.quiet.sm', { href: '#/' }, '← 返回工作台'),
        h('div.grow', h('h1', '新建论文核查'))),
      h('div.submit-grid',
        // Left: Source Card
        h('section.card.panel-card.col', { style: 'gap:1rem' },
          h('div.row.wrap', { style: 'justify-content:space-between' },
            h('h2', '1. 选择论文来源'),
            h('div.seg', { role: 'tablist' },
              h('button' + (sourceTab === 'upload' ? '.on' : ''), {
                type: 'button',
                role: 'tab',
                'aria-selected': String(sourceTab === 'upload'),
                onclick: () => { sourceTab = 'upload'; paint(); },
              }, '上传本地 PDF'),
              h('button' + (sourceTab === 'benchmark' ? '.on' : ''), {
                type: 'button',
                role: 'tab',
                'aria-selected': String(sourceTab === 'benchmark'),
                onclick: () => { sourceTab = 'benchmark'; paint(); },
              }, `评测集 / 样例 (${benchmarks.length})`))),
          sourceTab === 'upload' ? renderDropzone() : renderBenchmarkPicker(),
          h('label.f',
            h('span', '自定义标题（可选）'),
            h('input', {
              type: 'text',
              value: customTitle,
              placeholder: '留空将自动从 PDF 首页提取论文标题',
              oninput: e => { customTitle = e.target.value; },
            })),
          h('div.note.small',
            '扫描件或纯图 PDF 不会直接拦截，系统将自动提示并交由 OCR / 视觉通读尽力复核，同时在覆盖缺口中明确标注未提取范围。')
        ),

        // Right: Config Card
        h('section.card.panel-card.col', { style: 'gap:1.05rem' },
          h('h2', '2. 核查模式与引擎配置'),
          isPrecomp
            ? h('div.note.info', '已选择「直接导入预计算结果」，将直接载入本地已导出的报告、定位框与证据，无需重新调用程序扫描或 AI Harness。')
            : [
                h('div.col', { style: 'gap:.42rem' },
                  h('span.small', { style: 'font-weight:600;color:var(--ink-2)' }, '核查模式'),
                  h('div.mode-grid',
                    [
                      ['full', '完整核查', '23 项程序取证 + AI 独立通读、复算与补查'],
                      ['program_only', '仅程序扫描', '纯 Python 确定性取证，无需 API 密钥'],
                      ['citation_only', '仅引用核验', '专注假引用、撤稿与编号错配（联网查库）'],
                    ].map(([k, title, desc]) =>
                      h('button.opt-card' + (mode === k ? '.sel' : ''), {
                        type: 'button',
                        onclick: () => {
                          mode = k;
                          if (k === 'citation_only') online = true;
                          paint();
                        },
                      }, h('b', title), h('small', desc))))),

                mode === 'full' && h('div.col', { style: 'gap:.45rem' },
                  h('div.row', { style: 'justify-content:space-between' },
                    h('span.small', { style: 'font-weight:600;color:var(--ink-2)' }, '选择 AI Harness'),
                    h('span.faint.xs', '状态实时探测，密钥不外泄')),
                  h('div.harness-grid',
                    hList.map(x => {
                      const sel = harness === x.id;
                      const tip = !x.available ? (x.note || '当前环境不可用') : `${x.name} (${x.version || 'ready'})`;
                      return h('button.opt-card' + (sel ? '.sel' : ''), {
                        type: 'button',
                        disabled: !x.available,
                        title: tip,
                        onclick: () => {
                          harness = x.id;
                          model = x.default_model || '';
                          paint();
                        },
                      },
                        h('div.h-card-head',
                          h('b', x.name || HARNESS_LABEL[x.id] || x.id),
                          h('span.badge.' + (x.available ? 'ok' : 'bad'), x.available ? '可用' : '不可用')),
                        h('small',
                          fmtVer(x.version),
                          x.default_model ? (fmtVer(x.version) ? ' · ' : '') + x.default_model : ''),
                        x.requires_api_key && h('small',
                          `${x.env_var || 'API Key'}: ${x.api_configured ? '已配置 ✓' : '未配置 ✕'}`),
                        !x.available && x.note && h('small', { style: 'color:var(--sev-blocker)' }, x.note));
                    }))),

                mode === 'full' && h('label.f',
                  h('span', '模型覆盖（可选）'),
                  h('input', {
                    type: 'text',
                    value: model,
                    placeholder: curH?.default_model ? `留空使用默认：${curH.default_model}` : '输入模型名称',
                    oninput: e => { model = e.target.value; },
                  }),
                  curH?.models?.length > 0 && h('div.chips', { style: 'margin-top:.4rem' },
                    curH.models.map(m => h('button.chip' + (model === m ? '.on' : ''), {
                      type: 'button',
                      onclick: () => { model = m; paint(); },
                    }, m)))),

                h('div.note',
                  h('label.check',
                    h('input', {
                      type: 'checkbox',
                      checked: mode === 'citation_only' ? true : online,
                      disabled: mode === 'citation_only',
                      onchange: e => { online = e.target.checked; paint(); },
                    }),
                    h('span',
                      h('b', { style: 'font-size:.88rem' }, '启用联网参考文献核验 (--online)'),
                      h('span.sub.xs', { style: 'display:block;margin-top:.15rem' },
                        '仅向 Crossref、DBLP、arXiv、OpenAlex、Semantic Scholar 发送参考文献题名、作者与标识符元数据，不上传论文正文。默认开启；若需严格离线处理未公开稿件可取消勾选。'))))
              ],
          h('div.row', { style: 'justify-content:flex-end;margin-top:.4rem' },
            h('a.btn', { href: '#/' }, '取消'),
            submitBtn)
        )
      )
    );
  };

  paint();
  return () => nav._cleanup?.();
}
