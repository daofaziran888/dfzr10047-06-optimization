<template>
  <section class="receipt-page" data-testid="receipt-page">
    <header class="receipt-head">
      <div>
        <h2>发布回执 {{ receiptNo }}</h2>
        <p>同一回执可从重解析任务页和结果投递页打开；中断后也凭此编号回到同一轮次。</p>
      </div>
      <div class="head-actions">
        <RouterLink class="btn" data-testid="open-in-reparse" :to="reparseLink">
          在重解析任务页打开
        </RouterLink>
        <RouterLink class="btn primary" data-testid="back-to-round" :to="reparseLink">
          回到同一轮次继续操作
        </RouterLink>
        <RouterLink class="btn" data-testid="open-in-result-deliver" :to="resultDeliverLink">
          在结果投递页打开
        </RouterLink>
      </div>
    </header>

    <p v-if="error" class="error-text" data-testid="receipt-error">{{ error }}</p>
    <p v-if="loading" data-testid="receipt-loading">正在核对回执与目标受理记录…</p>

    <template v-if="receipt?.found">
      <div class="status-banner" :data-state="receipt.confirmation_state || receipt.state" data-testid="receipt-state">
        <strong>当前状态：{{ receipt.state }}</strong>
        <span>所属轮次：{{ receipt.round_no || '—' }}</span>
        <span>目标受理：{{ receipt.target_accepted ? '是' : '尚待核对' }}</span>
      </div>

      <section class="card" data-testid="receipt-associations">
        <h3>关联原次送达和新轮回执</h3>
        <dl class="grid">
          <div><dt>发布编号</dt><dd>{{ receipt.publication_no || '—' }}</dd></div>
          <div><dt>轮次编号</dt><dd data-testid="receipt-round">{{ receipt.round_no || '—' }}</dd></div>
          <div><dt>目标位置</dt><dd>{{ receipt.target_path || '—' }}</dd></div>
          <div v-for="(value, key) in receipt.associations || {}" :key="key">
            <dt>{{ key }}</dt>
            <dd>{{ value || '—' }}</dd>
          </div>
        </dl>
      </section>

      <div class="two-col">
        <section class="card old" data-testid="receipt-old-evidence">
          <h3>原次送达 / 旧件证据</h3>
          <template v-if="receipt.old_delivery || receipt.delivery">
            <dl class="grid">
              <div><dt>投递编号</dt><dd>{{ oldRow.投递记录编号 }}</dd></div>
              <div><dt>回执编号</dt><dd>{{ oldRow.回执编号 }}</dd></div>
              <div><dt>状态</dt><dd data-testid="receipt-old-status">{{ oldRow.status }}</dd></div>
              <div><dt>行数</dt><dd data-testid="receipt-old-row-count">{{ oldRow.投递行数 }}</dd></div>
              <div><dt>结论</dt><dd>{{ oldRow.投递结论 }}</dd></div>
            </dl>
            <ContentTable :columns="oldRow.内容列 || []" :rows="oldRow.内容行 || []" test-id="receipt-old-table" />
          </template>
          <p v-else>该回执没有更多原次送达明细。</p>
        </section>

        <section class="card new" data-testid="receipt-new-evidence">
          <h3>替换件字段和行数</h3>
          <template v-if="receipt.new_delivery">
            <dl class="grid">
              <div><dt>投递编号</dt><dd>{{ receipt.new_delivery.投递记录编号 }}</dd></div>
              <div><dt>状态</dt><dd>{{ receipt.new_delivery.status }}</dd></div>
              <div><dt>行数</dt><dd data-testid="receipt-new-row-count">{{ receipt.new_delivery.投递行数 }}</dd></div>
              <div><dt>字段数</dt><dd>{{ receipt.new_delivery.字段数 || receipt.new_delivery.内容列?.length }}</dd></div>
            </dl>
            <ContentTable
              :columns="receipt.new_delivery.内容列 || receipt.target?.actual_content?.columns || []"
              :rows="receipt.new_delivery.内容行 || receipt.target?.actual_content?.rows || []"
              test-id="receipt-new-table"
            />
          </template>
          <p v-else>历史普通投递回执没有替换件关联。</p>
        </section>
      </div>
    </template>

    <section v-else-if="!loading && !error" class="card">
      <p>找不到回执 {{ receiptNo }}。</p>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { reparseConsoleApi } from '@/api/reparse-console'
import ContentTable from '@/components/ContentTable.vue'

const route = useRoute()
const receiptNo = computed(() => String(route.params.receiptNo || ''))
const receipt = ref<any>(null)
const loading = ref(true)
const error = ref('')

const oldRow = computed<Record<string, any>>(() => receipt.value?.old_delivery || receipt.value?.delivery || {})
const reparseLink = computed(() => receipt.value?.links?.reparse_task || '/reparse_task')
const resultDeliverLink = computed(() => receipt.value?.links?.result_deliver || '/result_deliver')

onMounted(async () => {
  try {
    receipt.value = await reparseConsoleApi.receipt(receiptNo.value)
  } catch (e) {
    error.value = e instanceof Error ? e.message : '回执读取失败'
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.receipt-page { padding: 4px 0 24px; }
.receipt-head { display: flex; justify-content: space-between; gap: 14px; align-items: flex-start; margin-bottom: 12px; }
.receipt-head h2 { margin: 0 0 6px; }
.receipt-head p { color: var(--muted); font-size: 13px; margin: 0; max-width: 720px; }
.head-actions { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.status-banner { display: flex; gap: 18px; flex-wrap: wrap; background: #fffaeb; border: 1px solid #fedf89; border-radius: 10px; padding: 12px 14px; margin-bottom: 12px; font-size: 14px; }
.status-banner[data-state='replaced'] { background: #ecfdf3; border-color: #abefc6; }
.card { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; margin-bottom: 12px; }
.card h3 { margin: 0 0 10px; }
.grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 16px; margin: 0; }
.grid dt { font-size: 12px; color: var(--muted); }
.grid dd { margin: 2px 0 0; font-size: 13px; word-break: break-all; }
.two-col { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.old { border-left: 3px solid #f79009; }
.new { border-left: 3px solid #12b76a; }
@media (max-width: 1000px) { .two-col, .grid { grid-template-columns: 1fr; } .receipt-head { flex-direction: column; } }
</style>
