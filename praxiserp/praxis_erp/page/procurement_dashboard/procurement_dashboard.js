frappe.pages["procurement-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Procurement Dashboard"),
		single_column: true,
	});

	const e = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
	const money = (n) => {
		n = Number(n || 0);
		return n >= 100000
			? "₹" + (n / 100000).toFixed(2) + " L"
			: "₹" + Math.round(n).toLocaleString("en-IN");
	};

	const css = `
	<style>
	.pz{--ink:#1B2430;--mut:#5B6675;--line:#E3E6EB;--acc:#1F5FBF;font-family:inherit;color:var(--ink)}
	.pz *{box-sizing:border-box}
	.pz-sub{font-size:13px;color:var(--mut);margin:0 0 14px}
	.pz-links{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px}
	.pz-links a{padding:8px 14px;border:1px solid #D3D8E0;border-radius:999px;background:#fff;color:var(--ink);font-size:13px;font-weight:500;text-decoration:none}
	.pz-links a:hover{border-color:var(--acc);color:var(--acc)}
	.pz-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:14px;margin-bottom:16px}
	.pz-kpi{background:#fff;border:1px solid var(--line);border-radius:12px;padding:16px}
	.pz-kpi.warn{background:#FEF3C7}
	.pz-kpi .n{font-size:13px;font-weight:500;color:var(--mut)}
	.pz-kpi.warn .n,.pz-kpi.warn .t{color:#92400E}
	.pz-kpi .v{font-size:28px;font-weight:700;line-height:1.15;margin:8px 0}
	.pz-kpi .t{font-size:12px;color:var(--mut)}
	.pz-row{display:flex;flex-wrap:wrap;gap:14px;margin-bottom:16px}
	.pz-card{background:#fff;border:1px solid var(--line);border-radius:12px;padding:18px 20px;min-width:0}
	.pz-card h3{margin:0 0 12px;font-size:16px;font-weight:600}
	.pz-card h3 small{font-weight:400;font-size:12px;color:var(--mut);margin-left:8px}
	.pz-bars{height:210px;display:flex;align-items:flex-end;gap:12px}
	.pz-bar{flex:1 1 0;min-width:0;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;gap:6px;font-size:12px}
	.pz-bar i{display:block;width:100%;max-width:56px;background:var(--acc);border-radius:6px 6px 0 0}
	.pz-bar span{color:var(--mut)}
	.pz-st{margin-bottom:12px;font-size:13px}
	.pz-st div{display:flex;justify-content:space-between;margin-bottom:5px}
	.pz-st u{display:block;height:8px;background:#EDF0F4;border-radius:4px;text-decoration:none}
	.pz-st u b{display:block;height:8px;border-radius:4px}
	.pz-tw{overflow-x:auto}
	.pz-tr{display:grid;grid-template-columns:120px 1fr 1.6fr 90px 160px;gap:12px;align-items:center;padding:10px 0;border-bottom:1px solid #EDF0F4;font-size:13px;min-width:640px}
	.pz-tr.h{font-size:12px;font-weight:600;color:var(--mut);border-bottom:1px solid var(--line)}
	.pz-tr small{display:block;color:var(--mut);font-size:12px}
	.pz-tr a{font-weight:600;color:var(--ink)}
	.pz-btn{min-height:36px;padding:0 12px;border-radius:6px;border:1px solid #D3D8E0;background:#fff;font-size:13px;font-weight:600;cursor:pointer}
	.pz-btn.ok{background:var(--acc);border-color:var(--acc);color:#fff}
	.pz-btn.no{color:#B91C1C}
	.pz-li{display:flex;justify-content:space-between;gap:10px;padding:8px 0;border-top:1px solid #EDF0F4;font-size:13px}
	.pz-li b{white-space:nowrap}
	.pz-empty{font-size:13px;color:var(--mut);padding:8px 0}
	</style>`;

	const $main = $(wrapper).find(".layout-main-section");

	function render(d) {
		const k = d.kpis;
		const kpis = [
			["Total requests", k.total, "This financial year", ""],
			["Waiting for approval", k.waiting, k.waiting ? "Oldest: " + k.oldest_wait + " days" : "Nothing pending", "warn"],
			["Approved, awaiting PO", k.approved_awaiting_po, "With Procurement", ""],
			["Open purchase orders", k.open_po, "To receive or bill", ""],
			["Unpaid bills", money(k.unpaid_amount), k.unpaid_count + " bills, " + k.overdue_count + " overdue", ""],
			["Spend this year", money(k.spend), "FY " + d.fiscal_year, ""],
		]
			.map(
				([n, v, t, c]) =>
					`<div class="pz-kpi ${c}"><div class="n">${e(n)}</div><div class="v">${e(v)}</div><div class="t">${e(t)}</div></div>`
			)
			.join("");

		const maxM = Math.max(1, ...d.monthly.map((m) => m.amount));
		const bars = d.monthly
			.map(
				(m) =>
					`<div class="pz-bar"><b>${(m.amount / 100000).toFixed(1)}</b><i style="height:${Math.max(
						4,
						Math.round((m.amount / maxM) * 150)
					)}px"></i><span>${e(m.label)}</span></div>`
			)
			.join("");

		const colors = {
			"Ordered or closed": "#1F5FBF",
			Draft: "#8A94A6",
			"Waiting for approval": "#B45309",
			Approved: "#166534",
			Rejected: "#B91C1C",
		};
		const maxS = Math.max(1, ...Object.values(d.statuses));
		const sts = Object.entries(d.statuses)
			.map(
				([n, c]) =>
					`<div class="pz-st"><div><span>${e(n)}</span><b>${c}</b></div><u><b style="width:${Math.round(
						(c / maxS) * 100
					)}%;background:${colors[n]}"></b></u></div>`
			)
			.join("");

		const rows = d.waiting.length
			? d.waiting
					.map(
						(r) => `<div class="pz-tr">
				<a href="/app/material-request/${encodeURIComponent(r.name)}">${e(r.name)}</a>
				<span>${e(r.by)}<small>${e(r.dept)}</small></span>
				<span>${e(r.what)}<small>Waiting ${r.age} days</small></span>
				<b>${e(money(r.amount))}</b>
				<span><button class="pz-btn ok" data-act="Approve" data-name="${e(r.name)}">Approve</button>
				<button class="pz-btn no" data-act="Reject" data-name="${e(r.name)}">Reject</button></span></div>`
					)
					.join("")
			: `<div class="pz-empty">No requests are waiting for approval.</div>`;

		const list = (arr, fn, empty) =>
			arr.length ? arr.map(fn).join("") : `<div class="pz-empty">${empty}</div>`;

		const links = [
			["Requests", "/app/material-request"],
			["Purchase orders", "/app/purchase-order"],
			["Bills and invoices", "/app/purchase-invoice"],
			["Payments", "/app/payment-entry"],
			["Inventory", "/app/stock-balance"],
			["Suppliers", "/app/supplier"],
			["Reports", "/app/query-report/General Ledger"],
		]
			.map(([n, u]) => `<a href="${u}">${n}</a>`)
			.join("");

		$main.html(`${css}<div class="pz">
			<p class="pz-sub">Year-wise view: FY ${e(d.fiscal_year)}. Figures follow your own permissions.</p>
			<div class="pz-links">${links}</div>
			<div class="pz-kpis">${kpis}</div>
			<div class="pz-row">
				<div class="pz-card" style="flex:2 1 420px"><h3>Monthly spend<small>Rupees in lakh, purchase invoices</small></h3><div class="pz-bars">${bars}</div></div>
				<div class="pz-card" style="flex:1 1 300px"><h3>Requests by status</h3>${sts}</div>
			</div>
			<div class="pz-row">
				<div class="pz-card" style="flex:2 1 560px"><h3>Waiting for approval</h3>
					<div class="pz-tw"><div class="pz-tr h"><span>Request</span><span>Requested by</span><span>For</span><span>Amount</span><span>Action</span></div>${rows}</div></div>
				<div style="flex:1 1 280px;display:flex;flex-direction:column;gap:14px">
					<div class="pz-card"><h3>Services due soon</h3>${list(
						d.services,
						(s) => `<div class="pz-li"><span>${e(s.name)}</span><b>${e(s.due)}</b></div>`,
						"No services recorded yet."
					)}</div>
					<div class="pz-card"><h3>Low stock</h3>${list(
						d.low_stock,
						(s) => `<div class="pz-li"><span>${e(s.name)}</span><b style="color:#B91C1C">${e(Math.round(s.qty))} left</b></div>`,
						"Nothing below its safety stock."
					)}</div>
				</div>
			</div>
		</div>`);
	}

	function load() {
		frappe.call({
			method: "praxiserp.api.get_dashboard",
			freeze: false,
			callback: (r) => r.message && render(r.message),
		});
	}

	function act(name, action, reason) {
		frappe.call({
			method: "praxiserp.api.act",
			args: { name, action, reason },
			freeze: true,
			callback: () => {
				frappe.show_alert({ message: name + ": " + action + " done", indicator: "green" });
				load();
			},
		});
	}

	$main.on("click", "[data-act]", function () {
		const name = this.dataset.name;
		const action = this.dataset.act;
		if (action === "Reject") {
			frappe.prompt(
				[{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason for rejection"), reqd: 1 }],
				(v) => act(name, action, v.reason),
				__("Reject {0}", [name]),
				__("Reject")
			);
		} else {
			act(name, action);
		}
	});

	page.set_primary_action(__("New request"), () =>
		frappe.new_doc("Material Request", { material_request_type: "Purchase" })
	);
	page.set_secondary_action(__("Refresh"), load);
	wrapper.praxis_load = load;
	load();
};

frappe.pages["procurement-dashboard"].on_page_show = function (wrapper) {
	if (wrapper.praxis_load) wrapper.praxis_load();
};
