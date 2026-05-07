const state = {
  token: null,
  user: null,
  branches: [],
  branchId: null,
  tables: [],
  menu: [],
  orders: [],
  reservations: [],
  inventory: [],
  vendors: [],
  purchaseOrders: [],
  customers: [],
  report: null,
  salesReport: null,
  itemReport: [],
  taxReport: null,
  branchReport: [],
  customerInsights: null,
  audit: [],
  invoice: null,
  dashboard: null,
};

const money = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const roleCapabilities = {
  owner: { canCreateOrder: true, statuses: ['preparing', 'ready', 'served', 'paid'], kot: ['pending', 'preparing', 'ready', 'served'] },
  captain: { canCreateOrder: true, statuses: ['served', 'cancelled'], kot: [] },
  cashier: { canCreateOrder: false, statuses: ['paid'], kot: [] },
  kitchen_staff: { canCreateOrder: false, statuses: [], kot: ['pending', 'preparing', 'ready', 'served'] },
};

async function api(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const response = await fetch(path, { headers, ...options });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Request failed');
  return data;
}

async function optionalApi(path, fallback) {
  try {
    return await api(path);
  } catch (error) {
    return fallback;
  }
}

function branchQuery() {
  return state.branchId ? `?branch_id=${state.branchId}` : '';
}

function badge(status) {
  const positive = ['available', 'paid', 'ready', 'served', 'ok'];
  const warning = ['reserved', 'preparing', 'cleaning', 'low', true];
  const tone = positive.includes(status) ? 'ok' : warning.includes(status) ? 'warn' : 'neutral';
  return `<span class="badge ${tone}">${String(status).replace('_', ' ')}</span>`;
}

function renderIdentity() {
  const branch = state.branches.find(item => item.id === state.branchId);
  document.querySelector('#identity').innerHTML = state.user
    ? `Signed in as <strong>${state.user.name}</strong> (${badge(state.user.role)}) · Branch <strong>${branch?.name || 'Default'}</strong>`
    : 'Using legacy owner session for backwards-compatible API access.';
}

function renderMetrics() {
  const metrics = state.dashboard?.metrics || {};
  document.querySelector('#metrics').innerHTML = [
    ['Revenue today', money.format(Number(metrics.revenue_today || 0))],
    ['Open orders', metrics.open_orders || 0],
    ['Held orders', metrics.held_orders || 0],
    ['Reservations', metrics.upcoming_reservations || 0],
    ['Low stock', metrics.low_stock_items || 0],
  ].map(([label, value]) => `<article class="metric"><span>${label}</span><strong>${value}</strong></article>`).join('');
}

function renderTables() {
  document.querySelector('#tables').innerHTML = state.tables.map(table => `
    <div class="row">
      <header><h3>${table.name}</h3>${badge(table.status)}</header>
      <p>${table.capacity} seats · Branch #${table.branch_id}</p>
    </div>`).join('');
  document.querySelector('#table-select').innerHTML = state.tables
    .map(table => `<option value="${table.id}">${table.name} · ${table.status}</option>`).join('');
}

function renderMenu() {
  document.querySelector('#menu').innerHTML = state.menu.map(item => `
    <div class="row">
      <header><h3>${item.name}</h3><strong>${money.format(Number(item.price))}</strong></header>
      <p>${item.category} · Branch #${item.branch_id} · ${item.available ? 'Available' : 'Unavailable'}</p>
    </div>`).join('');
  document.querySelector('#menu-select').innerHTML = state.menu.filter(item => item.available)
    .map(item => `<option value="${item.id}">${item.name} · ${money.format(Number(item.price))}</option>`).join('');
}


function renderInvoice() {
  const target = document.querySelector('#invoice');
  if (!target) return;
  target.innerHTML = state.invoice ? `
    <div class="row">
      <header><h3>${state.invoice.invoice_number}</h3>${badge(state.invoice.order.status)}</header>
      <p>Total ${money.format(Number(state.invoice.order.total || 0))} · Paid ${money.format(Number(state.invoice.paid || 0))} · Due ${money.format(Number(state.invoice.balance_due || 0))}</p>
      <p>${state.invoice.receipt_footer}</p>
    </div>` : '';
}

function renderOrders() {
  const capabilities = roleCapabilities[state.user?.role || 'owner'] || roleCapabilities.owner;
  document.querySelector('#orders').innerHTML = state.orders.map(order => `
    <div class="row">
      <header><h3>#${order.id} ${order.guest_name}</h3>${badge(order.status)}</header>
      <p>Total ${money.format(Number(order.total))} · KOT ${badge(order.kot_status || 'pending')} · ${order.hold_reason ? `Held: ${order.hold_reason}` : 'Active'}</p>
      <p>${order.table_name || 'No table'} · GST ${money.format(Number(order.tax || 0))} · ${new Date(order.created_at).toLocaleString()}</p>
      <div class="order-actions">
        ${capabilities.statuses.map(status =>
          `<button class="secondary" data-order="${order.id}" data-status="${status}">${status}</button>`).join('')}
        ${capabilities.kot.map(status =>
          `<button class="secondary" data-order="${order.id}" data-kot="${status}">KOT ${status}</button>`).join('')}
        ${capabilities.canCreateOrder ? `<button class="secondary" data-order="${order.id}" data-hold="1">hold</button><button class="secondary" data-order="${order.id}" data-resume="1">resume</button>` : ''}
        <button class="secondary" data-order="${order.id}" data-invoice="1">invoice</button>
      </div>
    </div>`).join('') || '<p class="muted">No orders yet.</p>';
}

function renderReservations() {
  document.querySelector('#reservations').innerHTML = state.reservations.map(reservation => `
    <div class="row">
      <header><h3>${reservation.guest_name}</h3>${badge(reservation.status)}</header>
      <p>${reservation.party_size} guests · ${reservation.table_name || 'Unassigned'} · ${new Date(reservation.starts_at).toLocaleString()}</p>
    </div>`).join('');
}

function renderInventory() {
  document.querySelector('#inventory').innerHTML = state.inventory.map(item => `
    <div class="row">
      <header><h3>${item.name}</h3>${item.low_stock ? badge('low') : badge('ok')}</header>
      <p>${item.quantity} ${item.unit} on hand · par ${item.par_level} · cost ${money.format(Number(item.cost_per_unit || 0))}</p>
    </div>`).join('') || '<p class="muted">No inventory access.</p>';
}

function renderProcurement() {
  document.querySelector('#procurement').innerHTML = `
    <div class="row"><h3>Vendors</h3><p>${state.vendors.map(vendor => vendor.name).join(', ') || 'No vendor access'}</p></div>
    ${state.purchaseOrders.map(order => `<div class="row"><header><h3>PO #${order.id} ${order.vendor_name}</h3>${badge(order.status)}</header><p>${money.format(Number(order.subtotal || 0))}</p></div>`).join('')}
  `;
}

function renderCustomers() {
  document.querySelector('#customers').innerHTML = state.customers.map(customer => `
    <div class="row">
      <header><h3>${customer.name}</h3>${badge(`${customer.loyalty_points} pts`)}</header>
      <p>${customer.phone} · ${customer.visits} visits · ${money.format(Number(customer.total_spend || 0))}</p>
    </div>`).join('') || '<p class="muted">No CRM access.</p>';
}

function renderReport() {
  document.querySelector('#report').innerHTML = state.report ? `
    <div class="row"><h3>Revenue</h3><p>${money.format(Number(state.report.revenue || 0))} · Discounts ${money.format(Number(state.report.discounts || 0))}</p></div>
    <div class="row"><h3>Tax</h3><p>CGST ${money.format(Number(state.taxReport?.cgst || 0))} · SGST ${money.format(Number(state.taxReport?.sgst || 0))}</p></div>
    <div class="row"><h3>Inventory value</h3><p>${money.format(Number(state.report.inventory_value || 0))}</p></div>
    <div class="row"><h3>Customers</h3><p>${state.report.customers} total · ${state.customerInsights?.repeat_customers || 0} repeat</p></div>
    <div class="row"><h3>Top items</h3><p>${state.itemReport.slice(0, 3).map(item => `${item.item_name} ${money.format(Number(item.sales || 0))}`).join(' · ') || 'No sales yet'}</p></div>
    <div class="row"><h3>Branches</h3><p>${state.branchReport.map(branch => `${branch.branch_name}: ${money.format(Number(branch.revenue || 0))}`).join(' · ')}</p></div>
  ` : '<p class="muted">Reports are available to owner, captain, and cashier roles.</p>';
}


function renderAudit() {
  const target = document.querySelector('#audit');
  if (!target) return;
  target.innerHTML = state.audit.map(entry => `
    <div class="row">
      <header><h3>${entry.action}</h3>${badge(entry.actor_name || 'system')}</header>
      <p>#${entry.order_id} ${entry.guest_name || ''} · ${new Date(entry.created_at).toLocaleString()}</p>
    </div>`).join('') || '<p class="muted">No audit events yet.</p>';
}

function renderBranches() {
  const select = document.querySelector('#branch-select');
  select.innerHTML = state.branches.map(branch => `<option value="${branch.id}">${branch.name}</option>`).join('');
  select.value = String(state.branchId || state.branches[0]?.id || '');
  select.disabled = state.user?.role !== 'owner';
}

function renderFormPermissions() {
  const canCreateOrder = roleCapabilities[state.user?.role || 'owner']?.canCreateOrder;
  document.querySelectorAll('#order-form input, #order-form select, #order-form button')
    .forEach(element => { element.disabled = !canCreateOrder; });
  if (!canCreateOrder) document.querySelector('#form-message').textContent = 'This role can view orders but cannot create them.';
}

function render() {
  renderIdentity();
  renderBranches();
  renderMetrics();
  renderTables();
  renderMenu();
  renderOrders();
  renderInvoice();
  renderReservations();
  renderInventory();
  renderProcurement();
  renderCustomers();
  renderReport();
  renderAudit();
  renderFormPermissions();
}

async function login(role = document.querySelector('#role-select').value) {
  const session = await api('/api/auth/login', { method: 'POST', body: JSON.stringify({ role }) });
  state.token = session.token;
  state.user = session.user;
  state.branchId = session.user.branch_id || state.branchId;
}

async function load() {
  if (!state.token) await login();
  state.branches = await api('/api/branches');
  if (!state.branchId) state.branchId = state.branches[0]?.id;
  [state.dashboard, state.tables, state.menu, state.orders, state.reservations, state.inventory, state.vendors, state.purchaseOrders, state.customers, state.report, state.salesReport, state.itemReport, state.taxReport, state.branchReport, state.customerInsights, state.audit] = await Promise.all([
    optionalApi(`/api/dashboard${branchQuery()}`, { metrics: {} }),
    optionalApi(`/api/tables${branchQuery()}`, []),
    optionalApi(`/api/menu${branchQuery()}`, []),
    optionalApi(`/api/orders${branchQuery()}`, []),
    optionalApi(`/api/reservations${branchQuery()}`, []),
    optionalApi(`/api/inventory${branchQuery()}`, []),
    optionalApi(`/api/vendors${branchQuery()}`, []),
    optionalApi(`/api/purchase-orders${branchQuery()}`, []),
    optionalApi(`/api/customers${branchQuery()}`, []),
    optionalApi(`/api/reports/owner${branchQuery()}`, null),
    optionalApi(state.branchId ? `/api/reports/sales${branchQuery()}&period=daily` : '/api/reports/sales?period=daily', null),
    optionalApi(`/api/reports/items${branchQuery()}`, []),
    optionalApi(`/api/reports/tax${branchQuery()}`, null),
    optionalApi('/api/reports/branches', []),
    optionalApi(`/api/customers/insights${branchQuery()}`, null),
    optionalApi(`/api/audit${branchQuery()}`, []),
  ]);
  render();
}

document.querySelector('#role-select').addEventListener('change', async event => {
  document.querySelector('#form-message').textContent = '';
  state.branchId = null;
  await login(event.target.value);
  await load();
});
document.querySelector('#branch-select').addEventListener('change', async event => {
  state.branchId = Number(event.target.value);
  await load();
});
document.querySelector('#refresh').addEventListener('click', load);
document.querySelector('#orders').addEventListener('click', async event => {
  const button = event.target.closest('button[data-order]');
  if (!button) return;
  if (button.dataset.invoice) {
    state.invoice = await api(`/api/orders/${button.dataset.order}/invoice`);
    renderInvoice();
    return;
  }
  if (button.dataset.kot) {
    await api(`/api/orders/${button.dataset.order}/kot`, { method: 'PATCH', body: JSON.stringify({ kot_status: button.dataset.kot }) });
  } else if (button.dataset.hold) {
    await api(`/api/orders/${button.dataset.order}/hold`, { method: 'POST', body: JSON.stringify({ reason: 'Temporarily held from console' }) });
  } else if (button.dataset.resume) {
    await api(`/api/orders/${button.dataset.order}/resume`, { method: 'POST', body: JSON.stringify({}) });
  } else {
    const body = { status: button.dataset.status };
    if (button.dataset.status === 'paid') body.payment_mode = 'cash';
    await api(`/api/orders/${button.dataset.order}`, { method: 'PATCH', body: JSON.stringify(body) });
  }
  await load();
});

document.querySelector('#order-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const message = document.querySelector('#form-message');
  try {
    await api('/api/orders', {
      method: 'POST',
      body: JSON.stringify({
        guest_name: form.get('guest_name'),
        branch_id: state.branchId,
        table_id: Number(form.get('table_id')),
        items: [{ menu_item_id: Number(form.get('menu_item_id')), quantity: Number(form.get('quantity')) }],
      }),
    });
    event.currentTarget.reset();
    message.textContent = 'Order sent to kitchen.';
    await load();
  } catch (error) {
    message.textContent = error.message;
  }
});

load().catch(error => {
  document.body.insertAdjacentHTML('afterbegin', `<p class="row">Unable to load ServeNova: ${error.message}</p>`);
});
