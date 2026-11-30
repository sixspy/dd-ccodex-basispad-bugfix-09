window.InstrumentsView = {
  props: ["rows", "coverage"],
  computed: {
    coverageMap() {
      const m = {};
      for (const c of this.coverage || []) {
        for (const iid of c.covered_instruments || []) m[iid] = (m[iid] || 0) + 1;
      }
      return m;
    },
  },
  methods: {
    coveredBy(iid) {
      return this.coverageMap[iid] || 0;
    },
  },
  template: `
  <div class="panel">
    <h3>永续标的</h3>
    <table>
      <thead><tr><th>代码</th><th>名称</th><th>类型</th><th>报价</th><th>费率周期(h)</th><th>杠杆上限</th><th>限额覆盖簿</th><th>状态</th></tr></thead>
      <tbody>
        <tr v-for="r in rows" :key="r.id">
          <td>{{ r.symbol }}</td><td>{{ r.title }}</td><td>{{ r.kind }}</td>
          <td>{{ r.quote_ccy }}</td><td>{{ r.funding_interval_h }}</td><td>{{ r.max_leverage }}</td>
          <td>
            <span class="tag" :class="coveredBy(r.id) ? 'ok' : 'warn'">
              {{ coveredBy(r.id) ? coveredBy(r.id) + " 簿" : "无覆盖" }}
            </span>
          </td>
          <td><span class="tag" :class="r.status==='active'?'ok':''">{{ r.status }}</span></td>
        </tr>
      </tbody>
    </table>
  </div>`
};
