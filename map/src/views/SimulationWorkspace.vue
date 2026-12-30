<script setup lang="ts">
import { reactive, ref } from 'vue'
import { ArrowRight, Brain, Building2, ChevronDown, CloudRain, ScanLine, Waves } from '@lucide/vue'

const topics = [
  {
    id: 'oem',
    title: '遥感地物智能解译',
    icon: ScanLine,
    intro: '识别影像中的八类地表要素，查看地物的空间分布。',
    scope: '适用于定位影像的地表分类与分布分析，支持分批补充识别范围。',
    model: 'FasterSeg、SparseMask，按任务选择。',
    data: '地图圈选或上传的卫星影像，分类结果为算法估计。',
  },
  {
    id: 'buildings',
    title: '建筑轮廓与高度估计',
    icon: Building2,
    intro: '提取建筑轮廓并估算高度，查看三维白模和高度热图。',
    scope: '适用于区域建筑建模和高度分布分析，也可沿用已有轮廓估高。',
    model: 'SAMPolyBuild WHU-Mix 提取轮廓，RS3DAda 估算高度。',
    data: '圈选或上传的定位影像，可叠加已有建筑轮廓。白模和热图呈现估计结果。',
  },
  {
    id: 'flood',
    title: '城市内涝风险与绕行',
    icon: Waves,
    intro: '查看暴雨情景下的街段积水风险，比较常规路线和绕行路线。',
    scope: '适用于研究区的情景风险比较与车辆绕行分析。',
    model: '香港案例采用 CADDIES 地表模拟，结合道路等级和街段水深进行风险分级。',
    data: '香港案例使用 OpenStreetMap 路网、地形和模拟水深。历史调查记录单独显示。',
  },
  {
    id: 'drainage',
    title: '城市暴雨与排水方案比选',
    icon: CloudRain,
    intro: '回放降雨与排水过程，比较集中／分散与灰色／灰绿四种方案。',
    scope: '适用于降雨和管网条件一致时的四方案对照及模拟演示。',
    model: '离散输送模型与全寿命评价，比较排水表现、费用和环境影响。',
    data: '导入的管网、节点和研究区数据，以及配置的降雨过程。台北信义和珠江新城提供演示数据包。',
  },
  {
    id: 'urban-representation',
    title: '城市区域常态表征分析',
    icon: Brain,
    intro: '登记区域表征模型包与数据包，查看校验、验证结果和逐网格空间表现。',
    scope: '适用于不同城市和研究区域的常态表征学习下游验证。',
    model: 'ComSRE、CURE，以及后续可登记的区域表征模型。',
    data: '网格、POI、人流、OD、下游任务标签和模型权重按数据包登记。',
  },] as const

const imageDirectory = import.meta.env.BASE_URL + 'simulation-topics/'
const selectionKey = 'city-simulation-topic'
const recentTopic = ref(sessionStorage.getItem(selectionKey))
const expanded = reactive<Record<string, boolean>>({})

function selectTopic(id: string) {
  recentTopic.value = id
  sessionStorage.setItem(selectionKey, id)
}

function enterTopic(id: string, event?: MouseEvent | KeyboardEvent) {
  const target = event?.target as HTMLElement | null
  if (target?.closest('button, a, input, select, textarea')) return
  selectTopic(id)
  window.location.hash = `/simulation/${id}`
}
</script>

<template>
  <section class="simulation-workspace" aria-labelledby="simulation-title">
    <h1 id="simulation-title">智能分析与仿真</h1>
    <div class="topic-grid">
      <article
        v-for="topic in topics"
        :key="topic.id"
        class="topic-card"
        :class="{ 'is-expanded': expanded[topic.id], 'is-recent': recentTopic === topic.id }"
        :aria-labelledby="'topic-title-' + topic.id"
        role="link"
        tabindex="0"
        @click="enterTopic(topic.id, $event)"
        @keydown.enter="enterTopic(topic.id, $event)"
        @keydown.space.prevent="enterTopic(topic.id, $event)"
      >
        <div
          class="topic-image"
          aria-hidden="true"
          :style="{ backgroundImage: 'url(' + imageDirectory + topic.id + '.png)' }"
        ></div>
        <div class="topic-heading">
          <span class="topic-icon"><component :is="topic.icon" :size="20" aria-hidden="true" /></span>
          <h2 :id="'topic-title-' + topic.id">{{ topic.title }}</h2>
        </div>
        <div class="topic-content">
          <p v-show="!expanded[topic.id]" class="topic-intro">{{ topic.intro }}</p>
          <Transition name="topic-disclosure">
            <div v-show="expanded[topic.id]" :id="'topic-details-' + topic.id" class="topic-disclosure">
              <dl class="topic-details" tabindex="0">
                <div><dt>适用范围</dt><dd>{{ topic.scope }}</dd></div>
                <div><dt>使用模型</dt><dd>{{ topic.model }}</dd></div>
                <div><dt>数据</dt><dd>{{ topic.data }}</dd></div>
              </dl>
            </div>
          </Transition>
        </div>
        <div class="topic-actions">
          <button
            type="button"
            class="topic-details-button"
            :aria-controls="'topic-details-' + topic.id"
            :aria-expanded="!!expanded[topic.id]"
            @click.stop="expanded[topic.id] = !expanded[topic.id]"
          >
            {{ expanded[topic.id] ? '收起说明' : '展开说明' }}
            <ChevronDown :size="15" aria-hidden="true" />
          </button>
          <a class="topic-enter" :href="'#/simulation/' + topic.id" :aria-label="'进入' + topic.title"
            @click="selectTopic(topic.id)"
          >
            进入 <ArrowRight :size="16" aria-hidden="true" />
          </a>
        </div>
      </article>
    </div>
  </section>
</template>

<style scoped>
.simulation-workspace {
  position: absolute;
  inset: 64px 0 0;
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: clamp(16px, 2.3vw, 32px) clamp(16px, 3vw, 44px);
  overflow-x: hidden;
  overflow-y: auto;
  scrollbar-gutter: stable;
  color: var(--text);
}

h1 { margin: 0; font-size: clamp(22px, 2.2vw, 32px); font-weight: 680; }

.topic-grid {
  display: grid;
  flex: none;
  gap: 16px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, clamp(220px, 28vh, 300px));
  grid-auto-rows: clamp(220px, 28vh, 300px);
}

.topic-card {
  position: relative;
  isolation: isolate;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  overflow: hidden;
  cursor: pointer;
  padding: clamp(16px, 2vw, 28px);
  border: 1px solid #263e5a;
  border-radius: 14px;
  color: #fff;
  background: linear-gradient(115deg, #142b43, #355b70);
}

.topic-image,
.topic-card::before,
.topic-card::after {
  position: absolute;
  inset: 0;
}

.topic-image {
  z-index: -2;
  background-position: center;
  background-size: cover;
}

.topic-card::before {
  z-index: -1;
  content: '';
  background:
    linear-gradient(0deg, rgb(10 23 39 / 84%), transparent 38%),
    linear-gradient(90deg, #0e2036 0%, rgb(14 32 54 / 94%) 26%, rgb(14 32 54 / 65%) 52%, transparent 93%);
}

.topic-card::after { z-index: -1; content: ''; background: rgb(12 28 46 / 87%); opacity: 0; }
.topic-card.is-expanded::after { opacity: 1; }
.topic-card.is-recent { border-color: #5e96ff; box-shadow: 0 0 0 1px #5e96ff; }

.topic-heading { display: flex; align-items: center; gap: 12px; flex: none; }
.topic-heading h2 { margin: 0; font-size: clamp(18px, 1.85vw, 26px); font-weight: 650; line-height: 1.25; }
.topic-icon {
  display: grid;
  flex: none;
  width: 38px;
  height: 38px;
  place-items: center;
  border: 1px solid rgb(255 255 255 / 28%);
  border-radius: 9px;
  background: rgb(255 255 255 / 14%);
}

.topic-content { display: flex; flex-direction: column; min-height: 0; }
.topic-disclosure { display: grid; grid-template-rows: 1fr; min-height: 0; overflow: hidden; }
.topic-intro { max-width: 24em; margin: 0; color: #e8effa; font-size: 14px; line-height: 1.65; }
.topic-details { display: grid; gap: 8px; min-height: 0; margin: 0; overflow: auto; font-size: 13px; line-height: 1.5; }
.topic-details > div { display: grid; grid-template-columns: 4em minmax(0, 1fr); gap: 10px; }
.topic-details dt { color: #b5d4ff; font-weight: 650; }
.topic-details dd { margin: 0; }

.topic-actions { display: flex; flex: none; justify-content: space-between; gap: 8px; margin-top: auto; }
.topic-details-button,
.topic-enter {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 38px;
  padding: 0 12px;
  border: 1px solid transparent;
  border-radius: 7px;
  color: #fff;
  font: inherit;
  font-size: 13px;
  font-weight: 650;
}
.topic-details-button { border-color: rgb(255 255 255 / 40%); background: rgb(13 30 48 / 70%); cursor: pointer; }
.topic-details-button:hover, .topic-details-button:focus-visible { background: #294665; color: #fff; }
.topic-details-button[aria-expanded='true'] svg { transform: rotate(180deg); }
.topic-enter { min-width: 80px; background: #2457d6; text-decoration: none; }
.topic-enter:hover { background: #2d65f0; }
.topic-actions :focus-visible, .topic-details:focus-visible { outline: 2px solid #b5d4ff; outline-offset: 3px; }
.topic-details:focus-visible { outline-offset: -2px; }

@media (prefers-reduced-motion: no-preference) {
  .topic-card::after { transition: opacity 180ms ease; }
  .topic-details-button svg { transition: transform 180ms ease; }
  .topic-disclosure-enter-active,
  .topic-disclosure-leave-active { transition: grid-template-rows 200ms ease, opacity 180ms ease; }
  .topic-disclosure-enter-from,
  .topic-disclosure-leave-to { grid-template-rows: 0fr; opacity: 0; }
}

@media (hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference) {
  .topic-image { transition: transform 240ms ease-out; }
  .topic-card:not(.is-expanded):hover .topic-image { transform: scale(1.025); }
  .topic-card:not(.is-expanded):hover .topic-icon { animation: topic-icon-nudge 280ms ease-in-out; }
}

@keyframes topic-icon-nudge {
  30% { transform: rotate(-4deg); }
  68% { transform: rotate(3deg); }
}

@media (max-width: 767px) {
  .topic-grid {
    flex: initial;
    min-height: 0;
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: none;
    grid-auto-rows: minmax(210px, auto);
  }
  .topic-content { flex: none; }
  .topic-details { overflow: visible; }
}
@media (max-width: 600px) {
  .simulation-workspace { inset-block-start: 58px; padding: 16px 12px; }
}
</style>
