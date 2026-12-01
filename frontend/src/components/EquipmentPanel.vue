<template>
  <section class="equipment-panel" data-testid="equipment-panel">
    <header class="equipment-head">
      <div>
        <h3>器材领用</h3>
        <p class="page-desc">
          按出动时段和用途筛选能投入的整套器材，选中后出具器材领用凭单；
          手工登记的历史装备清单保持原样，只提示尚未查证的条件。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="equipment-refresh" type="button" @click="reloadAll">
          刷新领用记录
        </button>
      </div>
    </header>

    <form class="filter-bar" data-testid="equipment-filter" @submit.prevent="search">
      <label class="filter-item">
        <span>器材名称</span>
        <input v-model="condition.keyword" data-testid="equipment-keyword" placeholder="如：便携电源" />
      </label>
      <label class="filter-item">
        <span>用途</span>
        <input v-model="condition.purpose" data-testid="equipment-purpose" placeholder="如：应急供电" />
      </label>
      <label class="filter-item">
        <span>出动开始</span>
        <input v-model="condition.window_start" data-testid="equipment-window-start" placeholder="2026-08-16 08:00" />
      </label>
      <label class="filter-item">
        <span>出动结束</span>
        <input v-model="condition.window_end" data-testid="equipment-window-end" placeholder="2026-08-17 20:00" />
      </label>
      <label class="filter-item">
        <span>交接人（经办人）</span>
        <input v-model="condition.handler" data-testid="equipment-handler" placeholder="如：王调度" />
      </label>
      <button class="btn primary" data-testid="equipment-search" type="submit">筛选可领装备</button>
      <button
        v-if="deployRows.length"
        class="btn ghost"
        data-testid="equipment-fill-from-deploy"
        type="button"
        @click="fillFromDeploy()"
      >
        按本页调度单预填
      </button>
    </form>

    <p v-if="searchMessage" class="equipment-note" data-testid="equipment-search-message">{{ searchMessage }}</p>
    <p v-if="replaceHint" class="equipment-note" data-testid="equipment-replace-hint">
      已撤出器材的领用凭单进入“待换器材”。下方检索结果仍按原出动条件列出可代替的整机，
      在凭单行点“按原条件换一套整机”即可继续这次交接。
    </p>

    <div v-if="searchResult" class="equipment-grid">
      <div class="equipment-block">
        <h4>可领整套器材（{{ searchResult.items.length }}）</h4>
        <table class="data-table">
          <thead>
            <tr><th>器材名称</th><th>器材编号</th><th>用途</th><th>可出动时段</th><th>存放地点</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr
              v-for="item in searchResult.items"
              :key="`usable-${item.id}`"
              :data-testid="`equipment-result-${item.id}`"
            >
              <td>{{ item.器材名称 }}</td>
              <td>{{ item.器材编号 }}</td>
              <td>{{ item.用途 || '—' }}</td>
              <td>{{ item.可出动开始 }} 至 {{ item.可出动结束 }}</td>
              <td>{{ item.存放地点 || '—' }}</td>
              <td>
                <button
                  class="link"
                  type="button"
                  :data-testid="`equipment-claim-${item.id}`"
                  @click="issueClaim(item)"
                >
                  出具领用凭单
                </button>
              </td>
            </tr>
            <tr v-if="!searchResult.items.length">
              <td colspan="6" class="empty-state">没有符合出动时段和用途的整套器材</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="equipment-block">
        <h4>被条件挡下的器材（{{ searchResult.excluded.length }}）</h4>
        <ul class="equipment-list" data-testid="equipment-excluded">
          <li v-for="item in searchResult.excluded" :key="`excluded-${item.id}`">
            <strong>{{ item.器材名称 }}（{{ item.器材编号 || item.id }}）</strong>
            <span class="equipment-badge">{{ item.status }}</span>
            <span class="equipment-reason">{{ item.原因 }}</span>
          </li>
        </ul>
      </div>

      <div class="equipment-block">
        <h4>手工登记台账（{{ searchResult.unverified.length }}）</h4>
        <ul class="equipment-list" data-testid="equipment-unverified">
          <li
            v-for="item in searchResult.unverified"
            :key="`unverified-${item.id}`"
            :data-testid="`equipment-unverified-${item.id}`"
          >
            <strong>{{ item.器材名称 }}</strong>
            <span class="equipment-reason">原始记录：{{ item.原始记录 }}</span>
            <span class="equipment-reason">尚未查证：{{ item.未查证条件.join('、') }}</span>
          </li>
        </ul>
      </div>
    </div>

    <div class="equipment-block" data-testid="equipment-claims">
      <h4>领用凭单</h4>
      <table class="data-table">
        <thead>
          <tr><th>凭单编号</th><th>器材</th><th>队伍</th><th>经办人</th><th>状态</th><th>到手清单</th><th>交接说明</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr
            v-for="claim in claims"
            :key="`claim-${claim.id}`"
            :data-testid="`equipment-claim-row-${claim.id}`"
            :data-status="claim.status"
          >
            <td>{{ claim.凭单编号 }}</td>
            <td>{{ claim.器材名称 }}（{{ claim.器材编号 }}）</td>
            <td>{{ claim.队伍名称 || '—' }}</td>
            <td :data-testid="`equipment-claim-handler-${claim.id}`">{{ claim.经办人 }}</td>
            <td>
              {{ claim.status }}
              <span v-if="claim.器材已撤出" class="equipment-badge danger" data-testid="equipment-claim-withdrawn">
                器材已撤出
              </span>
            </td>
            <td :data-testid="`equipment-claim-delivered-list-${claim.id}`">
              {{ claim.交付设备清单 || '—' }}
            </td>
            <td>
              <span v-if="claim.是否已找到替代整机" class="equipment-ok" data-testid="equipment-claim-replaced">已找到替代整机</span>
              <span v-else-if="claim.待换说明" class="equipment-reason">{{ claim.待换说明 }}</span>
              <span v-else>—</span>
            </td>
            <td class="row-actions">
              <button
                v-if="claim.status === '待交接'"
                class="link"
                type="button"
                :data-testid="`equipment-deliver-${claim.id}`"
                @click="deliver(claim)"
              >
                确认交付
              </button>
              <button
                v-if="claim.status === '待换器材'"
                class="link"
                type="button"
                :data-testid="`equipment-replace-${claim.id}`"
                @click="replaceWithNext(claim)"
              >
                按原条件换一套整机
              </button>
              <button
                v-if="claim.status === '待交接' || claim.status === '已交付'"
                class="link"
                type="button"
                :data-testid="`equipment-withdraw-claim-${claim.id}`"
                @click="withdrawDuringClaim(claim)"
              >
                技术班撤出该器材
              </button>
              <button
                v-if="claim.status !== '已交付' && claim.status !== '已取消'"
                class="link"
                type="button"
                :data-testid="`equipment-cancel-${claim.id}`"
                @click="cancel(claim)"
              >
                取消
              </button>
            </td>
          </tr>
          <tr v-if="!claims.length">
            <td colspan="8" class="empty-state">暂无领用凭单</td>
          </tr>
        </tbody>
      </table>
    </div>

    <div class="equipment-block" data-testid="equipment-ledger">
      <h4>技术支撑确认投入与器材撤出</h4>
      <p class="page-desc">技术支撑确认投入前必须核对领用凭单；撤出会同步影响领用凭单和出动记录。</p>
      <ul class="equipment-list">
        <li v-for="entry in supportRows" :key="`support-${entry.id}`" :data-testid="`equipment-support-${entry.id}`">
          <strong>#{{ entry.id }} {{ entry.技术类型 }}</strong>
          <span class="equipment-badge">{{ entry.status }}</span>
          <span class="equipment-reason">
            器材：{{ entry.器材编号 || entry.投入设备 }}｜经办人：{{ entry.操作人员 }}
          </span>
          <input
            v-model="supportClaim[entry.id]"
            class="equipment-claim-input"
            :data-testid="`equipment-support-claim-${entry.id}`"
            placeholder="领用凭单号或编号"
          />
          <button
            class="link"
            type="button"
            :data-testid="`equipment-confirm-support-${entry.id}`"
            @click="confirmSupport(entry)"
          >
            核对领用凭单并确认投入
          </button>
          <button
            class="link"
            type="button"
            :data-testid="`equipment-withdraw-support-${entry.id}`"
            @click="withdrawSupport(entry)"
          >
            提交撤出
          </button>
        </li>
      </ul>
    </div>

    <div class="equipment-block" data-testid="equipment-ledger-list">
      <h4>器材台账</h4>
      <p class="page-desc">手工登记的历史装备清单保留原文，只标注尚未查证的条件。</p>
      <table class="data-table">
        <thead>
          <tr><th>器材名称</th><th>编号</th><th>登记方式</th><th>状态</th><th>当前领用人</th><th>备注</th></tr>
        </thead>
        <tbody>
          <tr
            v-for="row in ledgerRows"
            :key="`ledger-${row.id}`"
            :data-testid="`equipment-ledger-row-${row.id}`"
            :data-manual="row.登记方式 === '手工登记' ? 'true' : 'false'"
          >
            <td>{{ row.器材名称 }}</td>
            <td>{{ row.器材编号 || '—' }}</td>
            <td>{{ row.登记方式 }}</td>
            <td>{{ row.status }}</td>
            <td>{{ claimHandler(row.current_claim_id) }}</td>
            <td :data-testid="`equipment-ledger-note-${row.id}`">{{ row.备注说明 }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <p v-if="errorMessage" class="error-text" data-testid="equipment-error">{{ errorMessage }}</p>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'

import {
  cancelClaim,
  confirmTechSupport,
  createClaim,
  deliverClaim,
  listClaims,
  listEquipmentLedger,
  listTechSupport,
  replaceClaim,
  searchEquipment,
  withdrawBySupport,
  withdrawClaim,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

type EquipmentItem = {
  id: number
  器材名称: string
  器材编号: string
  用途: string
  可出动开始: string
  可出动结束: string
  存放地点: string
}

type ClaimRow = {
  id: number
  凭单编号: string
  器材名称: string
  器材编号: string
  队伍名称: string
  经办人: string
  status: string
  待换说明?: string
  交付设备清单?: string
  器材已撤出?: boolean
  是否已找到替代整机?: boolean
  team_deploy_id?: number | null
  用途?: string
  出动开始?: string
  出动结束?: string
}

type LedgerRow = {
  id: number
  器材名称: string
  器材编号: string
  登记方式: string
  status: string
  备注说明: string
  current_claim_id?: number | null
}

type SearchResult = {
  ok: boolean
  message: string
  items: EquipmentItem[]
  excluded: Array<{ id: number; 器材名称: string; 器材编号: string; status: string; 原因: string }>
  unverified: Array<{ id: number; 器材名称: string; 原始记录: string; 未查证条件: string[] }>
}

const props = withDefaults(
  defineProps<{ deployRows?: EntryRow[]; focusDeployId?: number | null }>(),
  { deployRows: () => [], focusDeployId: null },
)

const condition = ref({
  keyword: '便携电源',
  purpose: '应急供电',
  window_start: '2026-08-16 08:00',
  window_end: '2026-08-17 20:00',
  handler: '王调度',
})
const searchResult = ref<SearchResult | null>(null)
const searchMessage = ref('')
const claims = ref<ClaimRow[]>([])
const supportRows = ref<EntryRow[]>([])
const ledgerRows = ref<LedgerRow[]>([])
const supportClaim = ref<Record<number, string>>({})
const replaceHint = ref(false)
const errorMessage = ref('')

function claimHandler(claimId: number | null | undefined): string {
  if (!claimId) return '—'
  return claims.value.find((row) => row.id === claimId)?.经办人 || '—'
}

function matchClaim(entry: EntryRow): ClaimRow | undefined {
  const typed = String(supportClaim.value[Number(entry.id)] || '').trim()
  if (typed) {
    return claims.value.find(
      (row) => row.凭单编号 === typed || String(row.id) === typed,
    )
  }
  const equipmentNo = String(entry.器材编号 || '')
  return claims.value.find(
    (row) => row.器材编号 === equipmentNo && row.status === '已交付',
  ) || claims.value.find((row) => row.凭单编号 === String(entry.器材领用凭单 || ''))
}

async function reloadAll() {
  errorMessage.value = ''
  try {
    const [claimPayload, supportPayload, ledgerPayload] = await Promise.all([
      listClaims(),
      listTechSupport(),
      listEquipmentLedger(),
    ])
    claims.value = claimPayload.items as ClaimRow[]
    supportRows.value = supportPayload.items
    ledgerRows.value = ledgerPayload.items as LedgerRow[]
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '领用记录读取失败'
  }
}

async function search() {
  errorMessage.value = ''
  try {
    const result = (await searchEquipment(condition.value)) as SearchResult
    searchResult.value = result
    searchMessage.value = result.message
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '器材筛选失败'
  }
}

function fillFromDeploy(target?: EntryRow) {
  const deploy = target || props.deployRows.find((row) => row.器材名称 || row.装备用途)
  if (!deploy) return
  condition.value.keyword = String(deploy.器材名称 || '便携电源')
  condition.value.purpose = String(deploy.装备用途 || deploy.装备清单 || '')
  condition.value.window_start = String(deploy.出动时间 || '')
  condition.value.window_end = String(deploy.出动结束时间 || '')
}

async function issueClaim(item: EquipmentItem) {
  errorMessage.value = ''
  try {
    const deploy = props.deployRows.find((row) => row.器材名称 === item.器材名称)
    const result = await createClaim({
      ledger_id: item.id,
      经办人: condition.value.handler || '王调度',
      队伍名称: String(deploy?.队伍名称 || ''),
      team_deploy_id: deploy ? Number(deploy.id) : undefined,
      用途: condition.value.purpose,
      出动开始: condition.value.window_start,
      出动结束: condition.value.window_end,
    })
    if (!result.ok) throw new Error(result.message)
    searchMessage.value = result.message
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '出具领用凭单失败'
  }
}

async function deliver(claim: ClaimRow) {
  errorMessage.value = ''
  try {
    const result = await deliverClaim(claim.id, { 经办人: claim.经办人 })
    if (!result.ok) throw new Error(result.message)
    searchMessage.value = result.message
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '交付失败'
  }
}

async function replaceWithNext(claim: ClaimRow) {
  errorMessage.value = ''
  try {
    const next = (await searchEquipment({
      keyword: claim.器材名称,
      purpose: claim.用途 || condition.value.purpose,
      window_start: claim.出动开始 || condition.value.window_start,
      window_end: claim.出动结束 || condition.value.window_end,
    })) as SearchResult
    const candidate = next.items[0]
    if (!candidate) throw new Error('按原出动条件没有找到可代替的整机')
    const result = await replaceClaim(claim.id, { ledger_id: candidate.id })
    if (!result.ok) throw new Error(result.message)
    searchMessage.value = result.message
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '换机失败'
  }
}

async function cancel(claim: ClaimRow) {
  errorMessage.value = ''
  try {
    const result = await cancelClaim(claim.id, { 原因: '调度员取消领用' })
    if (!result.ok) throw new Error(result.message)
    searchMessage.value = result.message
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '取消失败'
  }
}

async function withdrawDuringClaim(claim: ClaimRow) {
  errorMessage.value = ''
  try {
    const result = await withdrawClaim(claim.id, '技术班确认电池异常，申领过程中提交撤出')
    if (!result.ok) throw new Error(result.message)
    searchMessage.value = result.message
    await reloadAll()
    await search()
    // 原出动条件不变，直接给出下一套符合要求的设备供换机选择。
    replaceHint.value = true
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '撤出失败'
  }
}

async function confirmSupport(entry: EntryRow) {
  errorMessage.value = ''
  try {
    const claim = matchClaim(entry)
    if (!claim) throw new Error('未找到与支撑记录匹配的领用凭单，请填写凭单号')
    const result = await confirmTechSupport(Number(entry.id), claim.id)
    if (!result.ok) throw new Error(result.message)
    searchMessage.value = result.message
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '确认投入失败'
  }
}

async function withdrawSupport(entry: EntryRow) {
  errorMessage.value = ''
  try {
    const matched = matchClaim(entry)
    const result = await withdrawBySupport(
      Number(entry.id),
      '技术班确认电池异常，提交撤出',
      matched ? { claim_id: matched.id } : {},
    )
    if (!result.ok) throw new Error(result.message)
    searchMessage.value = result.message
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '撤出失败'
  }
}

watch(
  () => props.focusDeployId,
  async (deployId) => {
    if (!deployId) return
    const deploy = props.deployRows.find((row) => Number(row.id) === Number(deployId))
    if (!deploy) return
    fillFromDeploy(deploy)
    await reloadAll()
    await search()
  },
)

onMounted(async () => {
  await reloadAll()
  await search()
})
</script>

<style scoped>
.equipment-panel {
  margin-top: 20px;
  border-top: 1px solid var(--border);
  padding-top: 16px;
}
.equipment-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 12px;
}
.equipment-head h3 { margin: 0 0 4px; }
.equipment-grid { display: grid; grid-template-columns: 1fr; gap: 12px; }
.equipment-block { background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 12px; margin-bottom: 12px; }
.equipment-block h4 { margin: 0 0 8px; font-size: 14px; }
.equipment-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; font-size: 13px; }
.equipment-list li { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.equipment-badge { background: #eef2ff; color: #3730a3; border-radius: 4px; padding: 1px 6px; font-size: 12px; }
.equipment-badge.danger { background: #fee4e2; color: #b42318; }
.equipment-reason { color: var(--muted); font-size: 12px; }
.equipment-ok { color: #027a48; font-size: 12px; }
.equipment-note { color: var(--muted); font-size: 13px; }
.equipment-claim-input { width: 130px; border: 1px solid var(--border); border-radius: 6px; padding: 3px 6px; font-size: 12px; }
</style>
