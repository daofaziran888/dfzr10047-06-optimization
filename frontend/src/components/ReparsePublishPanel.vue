<template>
  <section
    class="publish-console"
    data-testid="reparse-publish-console"
    data-confirm-page="replacement"
    aria-label="替换确认页"
  >
    <header class="console-head">
      <div>
        <h3>替换确认页 · 发布状态一致性控制台</h3>
        <p>
          同一轮次、同一发布回执、同一目标版本：旧件未确认也可先提交替换，
          但迟到旧回执只能留证，不能覆盖新轮结果。
        </p>
      </div>
      <div class="console-actions">
        <button class="btn ghost" data-testid="ensure-demo" type="button" @click="ensureDemo(true)">
          构造旧件 5 行 / 新件 6 行演练
        </button>
        <button class="btn" data-testid="reload-console" type="button" @click="reload">
          重新打开/刷新核对
        </button>
      </div>
    </header>

    <p v-if="message" class="console-message" data-testid="console-message">{{ message }}</p>
    <p v-if="error" class="error-text" data-testid="console-error">{{ error }}</p>

    <div class="round-bar">
      <label>
        <span>当前轮次</span>
        <select v-model="selectedRound" data-testid="round-select" @change="onRoundChange">
          <option v-for="item in data.rounds || []" :key="item.round_no" :value="item.round_no">
            {{ item.round_no }}
          </option>
        </select>
      </label>
      <span v-if="round?.task" class="round-meta" data-testid="round-meta">
        {{ round.task.重解析原因 }}
      </span>
      <span v-if="round?.target" class="target-meta" data-testid="target-window-state">
        目标写入窗口：{{ round.target.写入窗口状态 }}；目标状态：{{ round.target.write_state || round.target.status }}
      </span>
      <span v-if="data.consistency && !data.consistency.consistent" class="error-text" data-testid="consistency-errors">
        状态不一致：{{ data.consistency.errors.join('；') }}
      </span>
    </div>

    <div class="state-grid">
      <article
        class="state-card"
        :class="{ active: Boolean(states.old_unconfirmed) }"
        data-testid="state-old-pending"
        data-state-key="old-unconfirmed"
        :data-active="String(Boolean(states.old_unconfirmed))"
      >
        <span class="state-index">1</span>
        <h4>旧件未确认</h4>
        <p>{{ oldStateText }}</p>
      </article>
      <article
        class="state-card warn"
        :class="{ active: Boolean(states.target_unverified || states.interrupted) }"
        data-testid="state-target-pending"
        data-state-key="target-pending"
        :data-active="String(Boolean(states.target_unverified || states.interrupted))"
      >
        <span class="state-index">2</span>
        <h4>目标尚待核对</h4>
        <p>{{ targetStateText }}</p>
      </article>
      <article
        class="state-card ok"
        :class="{ active: Boolean(states.replaced) }"
        data-testid="state-replaced"
        data-state-key="replaced"
        :data-active="String(Boolean(states.replaced))"
      >
        <span class="state-index">3</span>
        <h4>真正完成替换</h4>
        <p>{{ states.replaced ? '目标当前版本、结果投递和任务状态已一致。' : '目标受理并核对回执后才会闭合。' }}</p>
      </article>
    </div>

    <div class="publish-layout">
      <div class="publish-main">
        <div class="action-panel">
          <label class="candidate-select">
            <span>重解析候选</span>
            <select v-model="candidateNo" data-testid="candidate-select">
              <option
                v-for="candidate in data.candidates || []"
                :key="candidate.候选编号"
                :value="candidate.候选编号"
              >
                {{ candidate.候选编号 }} · {{ candidate.候选行数 }} 行
              </option>
            </select>
          </label>
          <button
            class="btn primary"
            data-testid="submit-replacement"
            type="button"
            :disabled="busy"
            @click="submitReplacement"
          >
            选择候选并发布替换
          </button>
          <button
            class="btn"
            data-testid="duplicate-submit"
            type="button"
            :disabled="busy"
            @click="duplicateSubmit"
          >
            重复提交同一替换发布
          </button>
          <button
            class="btn"
            data-testid="backfill-old-receipt"
            type="button"
            :disabled="busy || !pub"
            @click="backfillOldReceipt"
          >
            在目标写入窗口补录旧回执
          </button>
          <label class="inline-check">
            <input v-model="interrupt" data-testid="interrupt-confirm" type="checkbox" />
            断开本次确认请求
          </label>
          <button
            class="btn primary"
            data-testid="confirm-replacement"
            type="button"
            :disabled="busy || !pub"
            @click="confirmReplacement(false)"
          >
            确认替换
          </button>
          <button
            class="btn danger"
            data-testid="disconnect-confirm"
            type="button"
            :disabled="busy || !pub"
            @click="confirmReplacement(true)"
          >
            断开确认请求
          </button>
          <button
            class="btn"
            data-testid="recover-publication"
            type="button"
            :disabled="busy || !pub"
            @click="recoverPublication"
          >
            恢复同一发布并核对
          </button>
          <button
            class="btn ghost"
            data-testid="recover-round"
            type="button"
            :disabled="busy"
            @click="recoverRound"
          >
            恢复整轮状态流转
          </button>
        </div>

        <div v-if="pub" class="receipt-panel" data-testid="publication-detail">
          <div class="title-line">
            <h4>发布回执：{{ pub.发布回执编号 }}</h4>
            <RouterLink
              class="link"
              data-testid="open-receipt"
              :to="`/receipt/${encodeURIComponent(String(pub.发布回执编号))}`"
            >
              打开发布回执
            </RouterLink>
            <RouterLink
              class="link"
              data-testid="open-receipt-in-deliver"
              :to="`/result_deliver?receipt=${encodeURIComponent(String(pub.发布回执编号))}`"
            >
              在结果投递页打开
            </RouterLink>
          </div>
          <dl class="detail-grid">
            <div><dt>所属轮次</dt><dd data-testid="publication-round">{{ pub.轮次编号 }}</dd></div>
            <div><dt>发布编号</dt><dd>{{ pub.发布编号 }}</dd></div>
            <div><dt>确认状态</dt><dd data-testid="publication-state">{{ pub.status }}</dd></div>
            <div><dt>替换状态</dt><dd data-testid="publication-replace-state">{{ pub.替换状态 || pub.confirmation_state }}</dd></div>
            <div><dt>目标位置</dt><dd>{{ pub.目标位置 }}</dd></div>
            <div><dt>旧件 / 新件</dt><dd>{{ pub.旧件行数 }} 行 / {{ pub.新件行数 }} 行</dd></div>
            <div><dt>幂等重放次数</dt><dd>{{ pub.幂等命中次数 || 0 }}</dd></div>
            <div><dt>原次送达</dt><dd>{{ pub.旧投递编号 }} / {{ pub.旧回执编号 }}</dd></div>
            <div><dt>新轮回执</dt><dd>{{ pub.新投递编号 }} / {{ pub.新回执编号 }}</dd></div>
          </dl>
          <ol v-if="pub.流转事件?.length" class="event-list" data-testid="event-list">
            <li v-for="(item, index) in pub.流转事件" :key="index">
              <time>{{ item.time }}</time>
              <span>{{ item.event }}</span>
            </li>
          </ol>
        </div>

        <div class="claim-card" data-testid="next-claimable-result" :data-claimable="String(Boolean(nextClaim))">
          <h4>下一次实际可领取的结果</h4>
          <template v-if="nextClaim">
            <p>
              <strong>{{ nextClaim.deliver_no }}</strong>
              ，实际 <strong data-testid="claim-row-count">{{ nextClaim.row_count }}</strong> 行，
              属于轮次 <strong data-testid="claim-round">{{ nextClaim.round_no }}</strong>，
              回执 {{ nextClaim.receipt_no }}
            </p>
            <button class="btn" data-testid="claim-next" type="button" :disabled="busy" @click="claimNext">
              领取下一份结果并登记
            </button>
            <div v-if="claimRecord" class="claim-ok" data-testid="claim-recorded">
              已登记领取：{{ claimRecord.领取编号 }} / {{ claimRecord.claimed_at }}
            </div>
          </template>
          <p v-else>目标尚未凭回执受理替换件，暂时没有可实际领取的新结果。</p>
        </div>
      </div>

      <aside class="evidence-side">
        <section class="evidence-card" data-testid="old-evidence-card">
          <div class="title-line">
            <h4>旧件证据（5 行）</h4>
            <button class="link" data-testid="open-old-evidence" type="button" @click="showOldEvidence = true">
              打开旧件证据
            </button>
          </div>
          <p v-if="oldDelivery">
            {{ oldDelivery.投递记录编号 }} · {{ oldDelivery.投递行数 }} 行 ·
            <span data-testid="old-receipt-state">{{ oldDelivery.status }}</span>
          </p>
          <p v-else>提交替换发布后关联原次送达。</p>
          <RouterLink
            v-if="oldDelivery?.回执编号"
            class="link"
            data-testid="open-old-receipt"
            :to="`/receipt/${encodeURIComponent(String(oldDelivery.回执编号))}`"
          >
            打开旧回执 {{ oldDelivery.回执编号 }}
          </RouterLink>
        </section>

        <section class="evidence-card" data-testid="new-evidence-card">
          <h4>替换件字段与行数回查（6 行）</h4>
          <p v-if="pub">字段数：{{ pub.字段数 || pub.内容列?.length || '—' }}；行数：{{ pub.新件行数 }}</p>
          <div v-if="pub?.内容列?.length" class="mini-table-wrap">
            <table class="mini-table" data-testid="new-content-table">
              <thead>
                <tr><th v-for="column in pub.内容列" :key="column">{{ column }}</th></tr>
              </thead>
              <tbody>
                <tr v-for="row in newContentRows" :key="String(row.rec_id || row.row_no)">
                  <td v-for="column in pub.内容列" :key="column">{{ row[column] }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </aside>
    </div>

    <div v-if="showOldEvidence" class="modal-backdrop" data-testid="old-evidence-modal" @click.self="showOldEvidence = false">
      <div class="modal evidence-modal" role="dialog" aria-modal="true">
        <div class="title-line">
          <h3>旧件证据 · 原始投递数据仍可打开</h3>
          <button class="btn ghost" type="button" @click="showOldEvidence = false">关闭</button>
        </div>
        <dl v-if="oldDelivery" class="detail-grid">
          <div><dt>投递编号</dt><dd data-testid="evidence-old-id">{{ oldDelivery.投递记录编号 }}</dd></div>
          <div><dt>回执编号</dt><dd>{{ oldDelivery.回执编号 }}</dd></div>
          <div><dt>状态</dt><dd>{{ oldDelivery.status }}</dd></div>
          <div><dt>行数</dt><dd data-testid="evidence-old-row-count">{{ oldDelivery.投递行数 }}</dd></div>
          <div><dt>目标位置</dt><dd>{{ oldDelivery.目标位置 }}</dd></div>
          <div><dt>结论</dt><dd>{{ oldDelivery.投递结论 }}</dd></div>
        </dl>
        <ContentTable :columns="oldDelivery?.内容列 || []" :rows="oldDelivery?.内容行 || []" test-id="old-content-table" />
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { reparseConsoleApi, type ConsoleRow } from '@/api/reparse-console'
import ContentTable from '@/components/ContentTable.vue'

const route = useRoute()
const data = ref<any>({ rounds: [], publications: [], candidates: [], targets: [] })
const selectedRound = ref('RT-PUB-56')
const selectedPubNo = ref('')
const candidateNo = ref('RC-PUB-56-NEW')
const interrupt = ref(false)
const busy = ref(false)
const message = ref('')
const error = ref('')
const claim = ref<any>(null)
const showOldEvidence = ref(false)

const queryString = (key: string): string => {
  const value = route.query[key]
  return Array.isArray(value) ? String(value[0] || '') : String(value || '')
}

const round = computed<ConsoleRow | undefined>(() =>
  data.value.rounds?.find((item: ConsoleRow) => item.round_no === selectedRound.value),
)

const pub = computed<ConsoleRow | undefined>(() => {
  if (selectedPubNo.value) {
    const found = data.value.publications?.find(
      (item: ConsoleRow) => String(item.发布编号) === selectedPubNo.value,
    )
    if (found) return found
  }
  return round.value?.latest_publication || data.value.selected_publication || undefined
})

const states = computed(() => round.value?.states || {
  old_unconfirmed: true,
  target_unverified: false,
  replaced: false,
  interrupted: false,
})

const oldDelivery = computed<ConsoleRow | undefined>(() => {
  const deliveries: ConsoleRow[] = round.value?.deliveries || []
  return deliveries.find((item) => String(item.投递记录编号) === String(pub.value?.旧投递编号))
    || deliveries.find((item) => String(item.投递记录编号) === 'RD-PUB-56-OLD')
    || deliveries[0]
})

const nextClaim = computed<ConsoleRow | null>(() => claim.value?.result || data.value.next_claimable || round.value?.next_claimable || null)
const claimRecord = computed<ConsoleRow | null>(() => claim.value?.result?.claim || null)
const newContentRows = computed<ConsoleRow[]>(() => {
  const delivery = round.value?.deliveries?.find(
    (item: ConsoleRow) => String(item.投递记录编号) === String(pub.value?.新投递编号),
  )
  return delivery?.内容行 || pub.value?.内容行 || []
})

const oldStateText = computed(() => {
  const old = oldDelivery.value
  if (!old) return '等待选择旧件。'
  if (old.status === '待确认' || old.回执状态 === '旧件未确认') return '旧件回执尚未确认，可以提交替换。'
  return `${old.status}；${old.投递结论 || old.生效状态 || '证据保留'}`
})

const targetStateText = computed(() => {
  if (states.value.interrupted) return '确认请求曾断开，但目标可能已经受理；请核对目标回执。'
  if (states.value.target_unverified) return '新件已写入目标窗口，尚未核对目标实际受理回执。'
  if (states.value.replaced) return '目标受理回执已核对一致。'
  return '提交替换后进入目标接收核对。'
})

async function ensureDemo(selectDemo = true) {
  busy.value = true
  error.value = ''
  try {
    data.value = await reparseConsoleApi.ensureDemo()
    if (selectDemo) selectedRound.value = 'RT-PUB-56'
    await reload()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '演练数据构造失败'
  } finally {
    busy.value = false
  }
}

async function reload() {
  error.value = ''
  try {
    const params: Record<string, string> = {}
    if (selectedRound.value) params.round_no = selectedRound.value
    if (selectedPubNo.value) params.publication_no = selectedPubNo.value
    if (queryString('receipt')) params.receipt_no = queryString('receipt')
    data.value = await reparseConsoleApi.console(params)
    if (!selectedPubNo.value && round.value?.latest_publication) {
      selectedPubNo.value = String(round.value.latest_publication.发布编号)
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '替换发布状态读取失败'
  }
}

function onRoundChange() {
  selectedPubNo.value = ''
  claim.value = null
  void reload()
}

async function submitReplacement() {
  busy.value = true
  error.value = ''
  message.value = ''
  try {
    const result = await reparseConsoleApi.submit({
      round_ref: selectedRound.value,
      candidate_no: candidateNo.value,
    })
    message.value = result.message
    if (!result.ok) throw new Error(result.message)
    selectedPubNo.value = String(result.publication?.发布编号 || '')
    await reload()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '替换发布失败'
  } finally {
    busy.value = false
  }
}

async function duplicateSubmit() {
  await submitReplacement()
}

async function backfillOldReceipt() {
  if (!pub.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await reparseConsoleApi.oldReceipt(String(pub.value.发布编号))
    message.value = result.message
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '旧回执补录失败'
  } finally {
    busy.value = false
  }
}

async function confirmReplacement(forcedInterrupt?: boolean) {
  if (!pub.value) return
  const shouldInterrupt = forcedInterrupt ?? interrupt.value
  busy.value = true
  error.value = ''
  try {
    const result = await reparseConsoleApi.confirm(String(pub.value.发布编号), shouldInterrupt)
    message.value = result.message
    if (!result.ok && !shouldInterrupt) throw new Error(result.message)
    await reload()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '确认替换失败'
  } finally {
    busy.value = false
  }
}

async function recoverPublication() {
  if (!pub.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await reparseConsoleApi.resume(String(pub.value.发布编号))
    message.value = result.message
    if (!result.ok) error.value = result.message
    await reload()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '恢复失败'
  } finally {
    busy.value = false
  }
}

async function recoverRound() {
  busy.value = true
  error.value = ''
  try {
    const result = await reparseConsoleApi.recoverRound(selectedRound.value)
    const recovery = result.recovery_results?.[0]
    message.value = recovery?.message || '本轮状态已核对恢复'
    await reload()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '整轮恢复失败'
  } finally {
    busy.value = false
  }
}

async function claimNext() {
  busy.value = true
  error.value = ''
  try {
    const result = await reparseConsoleApi.claimNext(selectedRound.value)
    message.value = result.message
    if (!result.ok) throw new Error(result.message)
    claim.value = result
  } catch (e) {
    error.value = e instanceof Error ? e.message : '领取失败'
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  const round = queryString('round')
  const publication = queryString('publication')
  if (round) selectedRound.value = round
  if (publication) selectedPubNo.value = publication
  await ensureDemo(false)
  if (publication) selectedPubNo.value = publication
  await reload()
})

watch(
  () => [route.query.round, route.query.publication],
  ([round, publication]) => {
    if (typeof round === 'string' && round && round !== selectedRound.value) {
      selectedRound.value = round
      selectedPubNo.value = typeof publication === 'string' ? publication : ''
      void reload()
      return
    }
    if (typeof publication === 'string' && publication) {
      selectedPubNo.value = publication
      void reload()
    }
  },
)
</script>

<style scoped>
.publish-console { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin: 12px 0 16px; }
.console-head, .title-line { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }
.console-head h3, .evidence-card h4, .claim-card h4 { margin: 0 0 6px; }
.console-head p { color: var(--muted); font-size: 13px; margin: 0; max-width: 900px; }
.console-actions { display: flex; gap: 8px; flex-shrink: 0; }
.console-message { background: #ecfdf3; border: 1px solid #abefc6; color: #067647; padding: 8px 10px; border-radius: 8px; font-size: 13px; }
.round-bar { display: flex; gap: 12px; align-items: end; margin: 12px 0; flex-wrap: wrap; }
.round-bar label span, .inline-check { font-size: 12px; color: var(--muted); display: block; margin-bottom: 4px; }
.round-bar select { min-width: 180px; padding: 7px 10px; border: 1px solid var(--border); border-radius: 6px; }
.round-meta { font-size: 13px; color: var(--muted); flex: 1; }
.target-meta { flex-basis: 100%; font-size: 12px; color: #475467; background: #f8fafc; border-radius: 6px; padding: 6px 8px; }
.state-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin: 12px 0; }
.state-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px; background: #f8fafc; opacity: .72; }
.state-card.active { opacity: 1; border-color: #f79009; background: #fffaeb; box-shadow: inset 0 0 0 1px #f79009; }
.state-card.ok.active { border-color: #12b76a; background: #ecfdf3; box-shadow: inset 0 0 0 1px #12b76a; }
.state-card.warn.active { border-color: #f79009; }
.state-index { display: inline-grid; place-items: center; width: 22px; height: 22px; border-radius: 50%; background: #1f2937; color: #fff; font-size: 12px; }
.state-card h4 { margin: 8px 0 4px; }
.state-card p { font-size: 13px; margin: 0; color: #475467; }
.publish-layout { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(280px, .65fr); gap: 12px; }
.action-panel { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 10px; border: 1px dashed var(--border); border-radius: 10px; margin-bottom: 12px; }
.inline-check { display: flex; gap: 6px; align-items: center; margin: 0; color: #344054; font-size: 13px; }
.btn.danger { border-color: #fda29b; background: #fef3f2; color: #b42318; }
.candidate-select span { display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; }
.candidate-select select { min-width: 220px; padding: 7px 10px; border: 1px solid var(--border); border-radius: 6px; }
.receipt-panel, .claim-card, .evidence-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-bottom: 12px; background: #fff; }
.detail-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 12px; margin: 8px 0; }
.detail-grid div { min-width: 0; }
.detail-grid dt { font-size: 12px; color: var(--muted); }
.detail-grid dd { margin: 2px 0 0; font-size: 13px; word-break: break-all; }
.event-list { margin: 8px 0 0; padding-left: 0; list-style: none; max-height: 180px; overflow: auto; }
.event-list li { display: grid; grid-template-columns: 150px 1fr; gap: 8px; padding: 6px 0; border-top: 1px solid #eef2f6; font-size: 12px; }
.event-list time { color: var(--muted); }
.claim-card { background: #f0f9ff; border-color: #7cd4fd; }
.claim-ok { color: #067647; font-size: 13px; margin-top: 6px; }
.evidence-side { min-width: 0; }
.mini-table-wrap { overflow: auto; max-height: 240px; border: 1px solid var(--border); border-radius: 8px; }
.mini-table { border-collapse: collapse; width: 100%; font-size: 12px; }
.mini-table th, .mini-table td { border-bottom: 1px solid #eef2f6; padding: 5px 7px; text-align: left; white-space: nowrap; }
.modal { width: min(900px, 100%); max-height: 88vh; overflow: auto; }
.evidence-modal { width: min(1000px, 100%); }
@media (max-width: 1100px) { .state-grid, .publish-layout { grid-template-columns: 1fr; } }
</style>
