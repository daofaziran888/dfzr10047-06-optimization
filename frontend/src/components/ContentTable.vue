<template>
  <div v-if="columns.length" class="content-table-wrap" :data-testid="testId">
    <table class="content-table">
      <thead>
        <tr>
          <th v-for="column in columns" :key="column">{{ column }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, index) in rows" :key="String(row.rec_id || row.row_no || index)">
          <td v-for="column in columns" :key="column">{{ row[column] ?? '—' }}</td>
        </tr>
      </tbody>
    </table>
  </div>
  <p v-else class="empty-content">暂无内容行可回查。</p>
</template>

<script setup lang="ts">
defineProps<{
  columns: string[]
  rows: Record<string, any>[]
  testId?: string
}>()
</script>

<style scoped>
.content-table-wrap { overflow: auto; border: 1px solid var(--border); border-radius: 8px; margin-top: 10px; }
.content-table { width: 100%; border-collapse: collapse; font-size: 13px; }
.content-table th, .content-table td { border-bottom: 1px solid #eef2f6; padding: 7px 9px; text-align: left; white-space: nowrap; }
.empty-content { color: var(--muted); font-size: 13px; }
</style>
