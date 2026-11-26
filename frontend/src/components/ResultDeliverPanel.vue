<template>
  <section class="deliver-console" data-testid="result-deliver-console">
    <header>
      <h3>替换发布回执核对</h3>
      <p>结果投递接收替换发布记录，并关联原次送达与新轮回执；同一回执可从这里和重解析页打开。</p>
    </header>
    <form class="receipt-lookup" @submit.prevent="lookup">
      <input
        v-model="receiptNo"
        data-testid="deliver-receipt-input"
        placeholder="输入发布回执 / 投递回执编号"
      />
      <button class="btn primary" data-testid="deliver-receipt-search" type="submit">打开发布回执</button>
      <RouterLink
        v-if="receipt?.found"
        class="btn"
        data-testid="deliver-open-receipt-page"
        :to="`/receipt/${encodeURIComponent(String(receipt.receipt_no))}`"
      >
        在独立回执页打开
      </RouterLink>
      <RouterLink
        v-if="receipt?.found"
        class="btn ghost"
        data-testid="deliver-back-round"
        :to="receipt.links?.reparse_task || '/reparse_task'"
      >
        回到同一轮次
      </RouterLink>
    </form>
    <p v-if="error" class="error-text">{{ error }}</p>

    <div class="pub-list" data-testid="deliver-publication-list">
      <div v-for="pub in publications" :key="pub.发布编号" class="pub-item" :data-publication="pub.发布编号">
        <div class="pub-main">
          <RouterLink class="link pub-receipt" :to="`/receipt/${encodeURIComponent(String(pub.发布回执编号))}`">
            {{ pub.发布回执编号 }}
          </RouterLink>
          <span>轮次 {{ pub.轮次编号 }}</span>
          <span>{{ pub.status }}</span>
        </div>
        <div class="pub-assoc">
          接收替换发布 {{ pub.发布编号 }}：原次送达
          <strong>{{ pub.旧投递编号 }}</strong>（{{ pub.旧件行数 }} 行）
          → 新轮投递 <strong>{{ pub.新投递编号 }}</strong>（{{ pub.新件行数 }} 行），
          新轮回执 {{ pub.新回执编号 }}
        </div>
      </div>
      <p v-if="!publications.length" class="empty-pub">暂无替换发布记录；可在重解析任务页发起。</p>
    </div>

    <div v-if="receipt?.found" class="receipt-summary" data-testid="deliver-receipt-summary">
      <strong>{{ receipt.receipt_no }}</strong>
      <span>轮次：{{ receipt.round_no || '—' }}</span>
      <span>状态：{{ receipt.state }}</span>
      <span>目标受理：{{ receipt.target_accepted ? '是' : '待核对' }}</span>
      <span v-if="receipt.associations?.关联原次送达 || receipt.associations?.原次送达">
        原次送达：{{ receipt.associations.关联原次送达 || receipt.associations.原次送达 }}
      </span>
      <span v-if="receipt.associations?.新轮投递 || receipt.associations?.新轮回执">
        新轮：{{ receipt.associations.新轮投递 || receipt.associations.新轮回执 }}
      </span>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { reparseConsoleApi } from '@/api/reparse-console'

const route = useRoute()
const receiptNo = ref('')
const receipt = ref<any>(null)
const publications = ref<any[]>([])
const error = ref('')

async function loadPublications() {
  try {
    const data = await reparseConsoleApi.console()
    publications.value = data.publications || []
  } catch {
    // 结果投递页的通用列表仍可独立使用，控制台加载失败不阻断页面。
  }
}

async function lookup() {
  if (!receiptNo.value.trim()) return
  error.value = ''
  try {
    receipt.value = await reparseConsoleApi.receipt(receiptNo.value.trim())
    if (!receipt.value?.found) error.value = '找不到该回执'
  } catch (e) {
    error.value = e instanceof Error ? e.message : '回执读取失败'
  }
}

onMounted(async () => {
  await loadPublications()
  const queryReceipt = route.query.receipt
  if (typeof queryReceipt === 'string' && queryReceipt) {
    receiptNo.value = queryReceipt
    await lookup()
  }
})
</script>

<style scoped>
.deliver-console { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; margin: 12px 0; }
.deliver-console h3 { margin: 0 0 4px; }
.deliver-console p { margin: 0 0 10px; color: var(--muted); font-size: 13px; }
.receipt-lookup { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.receipt-lookup input { min-width: 280px; padding: 7px 10px; border: 1px solid var(--border); border-radius: 6px; }
.receipt-summary { display: flex; gap: 14px; flex-wrap: wrap; margin-top: 10px; padding: 10px; background: #f8fafc; border-radius: 8px; font-size: 13px; }
.pub-list { display: grid; gap: 8px; margin: 10px 0; }
.pub-item { border: 1px solid var(--border); border-radius: 8px; padding: 9px 10px; background: #fcfdff; }
.pub-main { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; font-size: 13px; }
.pub-receipt { font-weight: 700; }
.pub-assoc { font-size: 13px; color: #475467; margin-top: 4px; }
.empty-pub { color: var(--muted); font-size: 13px; margin: 4px 0; }
</style>
