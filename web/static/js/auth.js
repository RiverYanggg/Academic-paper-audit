// Multi-user login, invite registration, first-run admin bootstrap, password change & admin console.
// Strictly pure DOM (ZERO innerHTML), styled for the neutral minimalist UI.
import { api, busy, toast } from './api.js';
import { h, popMenu, render, set, when } from './dom.js';

export const Auth = {
  state: null, // { auth_enabled, authenticated, needs_bootstrap, user }
  loaded: false,
};

let onAuthChange = null;
export function setAuthChangeHandler(fn) {
  onAuthChange = fn;
}

export async function loadAuth(force = false) {
  if (!force && Auth.loaded && Auth.state) return Auth.state;
  const st = await api('/auth/me');
  Auth.state = st;
  Auth.loaded = true;
  return st;
}

export async function doLogout() {
  try {
    await api('/auth/logout', {});
  } catch {
    // ignore network error on logout
  }
  Auth.state = {
    auth_enabled: true,
    authenticated: false,
    needs_bootstrap: false,
    user: null,
  };
  Auth.loaded = true;
  toast('已退出登录');
  if (location.hash && location.hash !== '#/') location.hash = '#/';
  onAuthChange?.();
}

async function copyText(text) {
  const val = String(text || '');
  if (!val) return;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(val);
      return;
    }
  } catch {
    // fall through to textarea fallback
  }
  const ta = h('textarea', { value: val, style: 'position:fixed;opacity:0' });
  document.body.append(ta);
  ta.select();
  try { document.execCommand('copy'); } catch { /* ignore */ }
  ta.remove();
}

function dialogModal(title, bodyEl, buildAction) {
  const close = () => d.close();
  const x = h('button.icon-btn', { type: 'button', 'aria-label': '关闭', onclick: close }, '×');
  const actionEl = buildAction ? buildAction(close) : null;
  const d = h('dialog.auth-dlg', { 'aria-label': title },
    h('div.row.dlg-head', h('h2.grow', title), x),
    bodyEl,
    h('div.row', h('span.grow'),
      h('button.btn', { type: 'button', onclick: close }, '取消'),
      actionEl));
  d.addEventListener('close', () => d.remove());
  document.body.append(d);
  d.showModal();
  return d;
}

export function userMenuControl() {
  const st = Auth.state;
  const u = st?.user;
  if (!st?.auth_enabled || !u) return null;

  const isAdmin = u.role === 'admin';
  const trigger = h('button.pick.user-pick', { type: 'button' },
    u.display_name || u.username,
    isAdmin && h('span.tag.adm', '管理员'));

  const menu = popMenu(trigger, close => {
    const quotaTxt = isAdmin || !u.daily_full_quota ? '深度审稿不限' : `24h 深度配额 ${u.daily_full_quota} 次`;
    return [
      h('div.pop-head', '@' + u.username, h('span', quotaTxt)),
      h('button.pop-item', {
        type: 'button',
        onclick: () => { close(); openPasswordModal(); },
      }, '账号与修改密码'),
      isAdmin && h('button.pop-item', {
        type: 'button',
        onclick: () => { close(); openAdminModal(); },
      }, '用户与邀请码管理'),
      h('button.pop-item.lv-high', {
        type: 'button',
        onclick: () => { close(); doLogout(); },
      }, '退出登录'),
    ];
  });

  return { el: menu.wrap, destroy: menu.destroy };
}

export function loginView(onAuthed) {
  const st = Auth.state || { auth_enabled: true, authenticated: false, needs_bootstrap: false, user: null };
  let tab = st.needs_bootstrap ? 'bootstrap' : 'login'; // 'bootstrap' | 'login' | 'register'
  const card = h('section.auth-card');
  const errBox = h('p.auth-err', { hidden: true });

  const showErr = msg => {
    if (!msg) {
      errBox.hidden = true;
      errBox.textContent = '';
    } else {
      errBox.textContent = msg;
      errBox.hidden = false;
    }
  };

  function paint() {
    showErr('');

    if (tab === 'bootstrap') {
      const uIn = h('input.in', { type: 'text', autocomplete: 'username', placeholder: '例如 admin（3–32 位字母/数字）', required: true });
      const nIn = h('input.in', { type: 'text', placeholder: '显示名称（可选，例如 课题组管理员）' });
      const pIn = h('input.in', { type: 'password', autocomplete: 'new-password', placeholder: '至少 8 位密码', required: true });
      const p2In = h('input.in', { type: 'password', autocomplete: 'new-password', placeholder: '再次输入密码', required: true });
      const subBtn = h('button.btn.pri.full', { type: 'submit' }, '创建管理员并进入');

      const form = h('form.auth-form', {
        onsubmit: async e => {
          e.preventDefault();
          showErr('');
          if (pIn.value !== p2In.value) {
            showErr('两次输入的密码不一致');
            return;
          }
          await busy(subBtn, async () => {
            try {
              const r = await api('/auth/bootstrap', {
                username: uIn.value.trim(),
                display_name: nIn.value.trim(),
                password: pIn.value,
              });
              Auth.state = { auth_enabled: true, authenticated: true, needs_bootstrap: false, user: r.user };
              Auth.loaded = true;
              toast('管理员账号已初始化');
              onAuthed?.();
            } catch (err) {
              showErr(err.message);
            }
          });
        },
      },
      h('p.auth-note', '首次启动多用户服务：请先创建管理员账号，已有历史记录将自动归属该账号。'),
      h('label.field', h('span', '管理员用户名'), uIn),
      h('label.field', h('span', '显示名称'), nIn),
      h('label.field', h('span', '登录密码'), pIn),
      h('label.field', h('span', '确认密码'), p2In),
      errBox,
      subBtn);

      set(card,
        h('div.auth-head',
          h('h1', '论文核查'),
          h('p.sub', '初始化管理员账号')),
        form);
      setTimeout(() => uIn.focus(), 0);
      return;
    }

    const tabs = h('div.seg.auth-tabs',
      h('button' + (tab === 'login' ? '.on' : ''), {
        type: 'button', onclick: () => { tab = 'login'; paint(); },
      }, '账号登录'),
      h('button' + (tab === 'register' ? '.on' : ''), {
        type: 'button', onclick: () => { tab = 'register'; paint(); },
      }, '邀请码注册'));

    if (tab === 'login') {
      const uIn = h('input.in', { type: 'text', autocomplete: 'username', placeholder: '输入用户名', required: true });
      const pIn = h('input.in', { type: 'password', autocomplete: 'current-password', placeholder: '输入登录密码', required: true });
      const subBtn = h('button.btn.pri.full', { type: 'submit' }, '登录');

      const form = h('form.auth-form', {
        onsubmit: async e => {
          e.preventDefault();
          showErr('');
          await busy(subBtn, async () => {
            try {
              const r = await api('/auth/login', {
                username: uIn.value.trim(),
                password: pIn.value,
              });
              Auth.state = { auth_enabled: true, authenticated: true, needs_bootstrap: false, user: r.user };
              Auth.loaded = true;
              toast(`欢迎回来，${r.user.display_name || r.user.username}`);
              onAuthed?.();
            } catch (err) {
              showErr(err.message);
            }
          });
        },
      },
      h('label.field', h('span', '用户名'), uIn),
      h('label.field', h('span', '密码'), pIn),
      errBox,
      subBtn,
      h('p.sub.xs.auth-foot', '课题组内部共享服务 · 每位成员的论文与核查报告互相隔离'));

      set(card,
        h('div.auth-head',
          h('h1', '论文核查'),
          h('p.sub', 'Academic Paper Audit')),
        tabs,
        form);
      setTimeout(() => uIn.focus(), 0);
      return;
    }

    const invIn = h('input.in', { type: 'text', placeholder: '例如 INV-XXXXXXXX-XXXXXXXX', required: true });
    const uIn = h('input.in', { type: 'text', autocomplete: 'username', placeholder: '3–32 位字母/数字/下划线', required: true });
    const nIn = h('input.in', { type: 'text', placeholder: '姓名或昵称（可选）' });
    const pIn = h('input.in', { type: 'password', autocomplete: 'new-password', placeholder: '至少 8 位密码', required: true });
    const p2In = h('input.in', { type: 'password', autocomplete: 'new-password', placeholder: '再次输入密码', required: true });
    const subBtn = h('button.btn.pri.full', { type: 'submit' }, '注册并登录');

    const form = h('form.auth-form', {
      onsubmit: async e => {
        e.preventDefault();
        showErr('');
        if (pIn.value !== p2In.value) {
          showErr('两次输入的密码不一致');
          return;
        }
        await busy(subBtn, async () => {
          try {
            const r = await api('/auth/register', {
              invite_code: invIn.value.trim(),
              username: uIn.value.trim(),
              display_name: nIn.value.trim(),
              password: pIn.value,
            });
            Auth.state = { auth_enabled: true, authenticated: true, needs_bootstrap: false, user: r.user };
            Auth.loaded = true;
            toast('注册成功，已自动登录');
            onAuthed?.();
          } catch (err) {
            showErr(err.message);
          }
        });
      },
    },
    h('label.field', h('span', '邀请码'), invIn),
    h('label.field', h('span', '用户名'), uIn),
    h('label.field', h('span', '显示名称'), nIn),
    h('label.field', h('span', '登录密码'), pIn),
    h('label.field', h('span', '确认密码'), p2In),
    errBox,
    subBtn);

    set(card,
      h('div.auth-head',
        h('h1', '论文核查'),
        h('p.sub', '使用课题组邀请码注册')),
      tabs,
      form);
    setTimeout(() => invIn.focus(), 0);
  }

  paint();
  render(h('main.auth-wrap', card));
  return () => {};
}

export function openPasswordModal() {
  const oldIn = h('input.in', { type: 'password', autocomplete: 'current-password', placeholder: '输入当前密码' });
  const newIn = h('input.in', { type: 'password', autocomplete: 'new-password', placeholder: '输入新密码（至少 8 位）' });
  const new2In = h('input.in', { type: 'password', autocomplete: 'new-password', placeholder: '再次输入新密码' });
  const u = Auth.state?.user;

  dialogModal('账号与密码',
    h('div.auth-form',
      u && h('p.auth-note',
        `当前账号：${u.display_name || u.username}（@${u.username}，${u.role === 'admin' ? '管理员' : '成员'}）`
        + (u.role !== 'admin' ? ` · 深度审稿配额：${u.daily_full_quota > 0 ? u.daily_full_quota + ' 次/24小时' : '不限'}` : '')),
      h('label.field', h('span', '当前密码'), oldIn),
      h('label.field', h('span', '新密码'), newIn),
      h('label.field', h('span', '确认新密码'), new2In)),
    close => h('button.btn.pri', {
      type: 'button',
      onclick: e => busy(e.currentTarget, async () => {
        if (!oldIn.value || !newIn.value) throw new Error('请填写完整密码');
        if (newIn.value !== new2In.value) throw new Error('两次输入的新密码不一致');
        await api('/auth/password', { old_password: oldIn.value, new_password: newIn.value });
        close();
        toast('密码已修改（其他设备登录态已失效）');
      }),
    }, '保存新密码'));
}

export function openAdminModal() {
  let tab = 'users'; // 'users' | 'invites'
  let users = [];
  let invites = [];
  const body = h('div.admin-body');
  const tabBar = h('div.seg');

  const close = () => dlg.close();
  const dlg = h('dialog.admin-modal', { 'aria-label': '用户与邀请码管理' },
    h('div.row.dlg-head',
      h('div.grow',
        h('h2', '用户与邀请码管理'),
        h('p.sub.xs', '仅管理员可见：开通组内成员账号、调整每日深度审稿配额、生成邀请码')),
      h('button.icon-btn', { type: 'button', onclick: close, 'aria-label': '关闭' }, '×')),
    tabBar,
    body,
    h('div.row', h('span.grow'),
      h('button.btn', { type: 'button', onclick: close }, '关闭')));

  const loadAll = async () => {
    const [uRes, iRes] = await Promise.all([api('/admin/users'), api('/admin/invites')]);
    users = uRes.users || [];
    invites = iRes.invites || [];
    paint();
  };

  const paintTabs = () => {
    set(tabBar,
      h('button' + (tab === 'users' ? '.on' : ''), {
        type: 'button', onclick: () => { tab = 'users'; paint(); },
      }, `成员账号 (${users.length})`),
      h('button' + (tab === 'invites' ? '.on' : ''), {
        type: 'button', onclick: () => { tab = 'invites'; paint(); },
      }, `邀请码 (${invites.length})`));
  };

  const openResetPwd = u => {
    const pwIn = h('input.in', { type: 'password', placeholder: '输入新密码（至少 8 位）' });
    dialogModal(`重置密码：${u.username}`,
      h('div.auth-form',
        h('p.sub.xs', '重置后该用户所有已登录会话将立即失效。'),
        h('label.field', h('span', '新密码'), pwIn)),
      c => h('button.btn.pri', {
        type: 'button',
        onclick: e => busy(e.currentTarget, async () => {
          await api(`/admin/users/${encodeURIComponent(u.id)}`, { password: pwIn.value }, 'PATCH');
          c();
          toast(`已重置 ${u.username} 的密码`);
        }),
      }, '确认重置'));
  };

  const openEditQuota = u => {
    const qIn = h('input.in', { type: 'number', min: '0', value: String(u.daily_full_quota ?? 10) });
    dialogModal(`调整配额：${u.username}`,
      h('div.auth-form',
        h('label.field',
          h('span', '每 24 小时深度审稿上限（0 表示不限）'),
          qIn)),
      c => h('button.btn.pri', {
        type: 'button',
        onclick: e => busy(e.currentTarget, async () => {
          await api(`/admin/users/${encodeURIComponent(u.id)}`, { daily_full_quota: Number(qIn.value || 0) }, 'PATCH');
          c();
          toast('配额已更新');
          await loadAll();
        }),
      }, '保存'));
  };

  function paint() {
    paintTabs();
    const me = Auth.state?.user;

    if (tab === 'users') {
      const uIn = h('input.in', { type: 'text', placeholder: '小写字母/数字' });
      const nIn = h('input.in', { type: 'text', placeholder: '可选' });
      const pIn = h('input.in', { type: 'password', placeholder: '至少 8 位' });
      const qIn = h('input.in', { type: 'number', min: '0', value: '10', title: '每 24 小时深度审稿上限（0 表示不限）' });
      const rSel = h('select.in',
        h('option', { value: 'member' }, '普通成员'),
        h('option', { value: 'admin' }, '管理员'));

      const addRow = h('form.admin-form', {
        onsubmit: async e => {
          e.preventDefault();
          const btn = e.currentTarget.querySelector('button[type="submit"]');
          await busy(btn, async () => {
            await api('/admin/users', {
              username: uIn.value.trim(),
              display_name: nIn.value.trim(),
              password: pIn.value,
              role: rSel.value,
              daily_full_quota: Number(qIn.value || 0),
            });
            uIn.value = '';
            nIn.value = '';
            pIn.value = '';
            toast('账号已创建');
            await loadAll();
          });
        },
      },
      h('div.admin-grid',
        h('label.field', h('span', '用户名'), uIn),
        h('label.field', h('span', '显示名'), nIn),
        h('label.field', h('span', '初始密码'), pIn),
        h('label.field.w-role', h('span', '角色'), rSel),
        h('label.field.w-quota', h('span', '24h深度配额(0不限)'), qIn),
        h('button.btn.pri.sm', { type: 'submit' }, '+ 新建账号')));

      const listEl = h('div.admin-list', users.map(u => {
        const isSelf = me && me.id === u.id;
        return h('div.admin-row',
          h('div.grow.min0',
            h('div.admin-title',
              h('b', u.display_name || u.username),
              h('span.sub.xs.mono', '@' + u.username),
              h('span.tag' + (u.role === 'admin' ? '.adm' : ''), u.role === 'admin' ? '管理员' : '成员'),
              !u.enabled && h('span.tag.bad', '已停用')),
            h('div.sub.xs.num',
              `核查数 ${u.job_count || 0} · 24h深度配额 ${u.role === 'admin' || !u.daily_full_quota ? '不限' : u.daily_full_quota + ' 次'}`
              + (u.last_login ? ` · 最近登录 ${when(u.last_login)}` : ' · 尚未登录'))),
          h('div.admin-acts',
            u.role !== 'admin' && h('button.btn.xs', { type: 'button', onclick: () => openEditQuota(u) }, '配额'),
            h('button.btn.xs', { type: 'button', onclick: () => openResetPwd(u) }, '改密'),
            !isSelf && h('button.btn.xs' + (u.enabled ? '.danger' : ''), {
              type: 'button',
              onclick: e => busy(e.currentTarget, async () => {
                await api(`/admin/users/${encodeURIComponent(u.id)}`, { enabled: !u.enabled }, 'PATCH');
                toast(u.enabled ? `已停用 ${u.username}` : `已启用 ${u.username}`);
                await loadAll();
              }),
            }, u.enabled ? '停用' : '启用')));
      }));

      set(body, addRow, listEl);
      return;
    }

    const usesIn = h('input.in', { type: 'number', min: '1', max: '200', value: '5' });
    const daysIn = h('input.in', { type: 'number', min: '0', max: '365', value: '7' });
    const quotaIn = h('input.in', { type: 'number', min: '0', value: '10' });
    const noteIn = h('input.in', { type: 'text', placeholder: '备注（如 2026春季课题组）' });

    const createInvForm = h('form.admin-form', {
      onsubmit: async e => {
        e.preventDefault();
        const btn = e.currentTarget.querySelector('button[type="submit"]');
        await busy(btn, async () => {
          const r = await api('/admin/invites', {
            max_uses: Number(usesIn.value || 1),
            expires_days: Number(daysIn.value || 0),
            daily_full_quota: Number(quotaIn.value || 10),
            note: noteIn.value.trim(),
          });
          noteIn.value = '';
          const code = r.invite?.code;
          if (code) await copyText(code);
          toast(code ? `已生成并复制邀请码：${code}` : '已生成邀请码');
          await loadAll();
        });
      },
    },
    h('div.admin-grid',
      h('label.field.w-sm', h('span', '可用人数'), usesIn),
      h('label.field.w-sm', h('span', '有效天数'), daysIn),
      h('label.field.w-sm', h('span', '24h配额'), quotaIn),
      h('label.field.grow', h('span', '备注'), noteIn),
      h('button.btn.pri.sm', { type: 'submit' }, '+ 生成邀请码')));

    const invList = invites.length
      ? h('div.admin-list', invites.map(inv => {
          const expired = inv.expires && inv.expires <= Date.now() / 1000;
          const full = inv.used_count >= inv.max_uses;
          return h('div.admin-row',
            h('div.grow.min0',
              h('div.admin-title',
                h('code.mono', inv.code),
                full && h('span.tag', '已用完'),
                expired && !full && h('span.tag.bad', '已过期'),
                !full && !expired && h('span.tag.ok', '有效')),
              h('div.sub.xs.num',
                `已用 ${inv.used_count}/${inv.max_uses} · 配额 ${inv.daily_full_quota || '不限'}`
                + (inv.note ? ` · ${inv.note}` : ''))),
            h('div.admin-acts',
              h('button.btn.xs', {
                type: 'button',
                onclick: async () => { await copyText(inv.code); toast('已复制邀请码'); },
              }, '复制'),
              h('button.btn.xs.danger', {
                type: 'button',
                onclick: e => busy(e.currentTarget, async () => {
                  await api(`/admin/invites/${encodeURIComponent(inv.code)}`, undefined, 'DELETE');
                  toast('已删除邀请码');
                  await loadAll();
                }),
              }, '删除')));
        }))
      : h('p.empty', '还没有邀请码，点击上方按钮即可生成。');

    set(body, createInvForm, invList);
  }

  dlg.addEventListener('close', () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  set(body, h('p.empty', '正在加载…'));
  loadAll().catch(e => set(body, h('p.auth-err', e.message)));
}
