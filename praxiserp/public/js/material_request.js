frappe.ui.form.on("Material Request", {
	refresh(frm) {
		if (frm.is_new()) return;

		const steps = ["Requested", "Manager approval", "Procurement", "Bill uploaded", "Accounts check", "Paid"];
		const state = frm.doc.workflow_state || (frm.doc.docstatus === 1 ? "Approved" : "Draft");
		let current = 0;
		if (state === "Pending Manager Approval") current = 1;
		else if (state === "Approved") {
			current = ["Ordered", "Received", "Partially Received"].includes(frm.doc.status) ? 3 : 2;
		}
		const rejected = state === "Rejected";

		const html = steps
			.map((s, i) => {
				let bg = "#EDF0F4", fg = "#5B6675", dot = "#8A94A6";
				if (i < current) { bg = "#DCFCE7"; fg = "#166534"; dot = "#166534"; }
				else if (i === current) {
					if (rejected) { bg = "#FEE2E2"; fg = "#B91C1C"; dot = "#B91C1C"; }
					else { bg = "#FEF3C7"; fg = "#92400E"; dot = "#B45309"; }
				}
				return `<span style="display:inline-flex;align-items:center;gap:8px;padding:6px 12px;margin:0 8px 6px 0;border-radius:999px;background:${bg};color:${fg};font-size:13px;font-weight:600"><span style="width:8px;height:8px;border-radius:50%;background:${dot};display:inline-block"></span>${__(s)}</span>`;
			})
			.join("");

		frm.dashboard.clear_headline();
		frm.dashboard.set_headline(html);
	},
});
