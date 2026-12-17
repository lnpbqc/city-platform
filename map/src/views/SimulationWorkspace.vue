<script setup lang="ts">
import { ScanLine, Layers } from '@lucide/vue'
</script>
<template>
  <section class="simulation-workspace">
    <header><h1>仿真推演专题</h1><p>选择专题，进入独立工作区</p></header>
    <div class="topic-grid">
      <a class="topic-card panel" href="#/simulation/oem"><span class="topic-icon"><ScanLine :size="28" /></span><strong>OEM 遥感解译</strong><span>圈选卫星影像，识别八类地表。分批补充范围，保存为可查询的地图图层。</span><b>进入专题 →</b></a>
      <a class="topic-card panel" href="#/simulation/drainage"><span class="topic-icon"><Layers :size="28" /></span><strong>城市暴雨 · 排水方案比选</strong><span>加载平台图层与排水数据包，对比集中、分散和灰绿四情景，回放输水过程与全寿命评价。当前为模拟演示。</span><b>进入专题 →</b></a>
      <a class="topic-card panel" href="#/simulation/buildings"><span class="topic-icon"><Layers :size="28" /></span><strong>建筑轮廓与高度</strong><span>圈选或上传定位影像，生成建筑白模或连续高度热图，预览后发布地图图层。</span><b>进入专题 →</b></a>
      <a class="topic-card panel" href="#/simulation/flood"><span class="topic-icon"><Layers :size="28" /></span><strong>内涝风险</strong><span>按区域查看街段积水深度、风险等级与情景绕行路线。</span><b>进入专题 →</b></a>
    </div>
  </section>
</template>
<style scoped>
.simulation-workspace { position: absolute; inset: 80px 16px 16px; overflow: auto; color: var(--text); font-size: 14px; }
h1 { margin: 0; font-size: 20px; font-weight: 650; }
header { padding: 0 4px; } header p { color: #64748b; font-size: 12px; }
a { color: inherit; text-decoration: none; border-radius: 5px; }
a:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
.topic-grid { padding: 24px 4px; display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 360px)); gap: 20px; }
.topic-card { display: flex; flex-direction: column; align-items: start; text-align: left; padding: 28px; gap: 16px; min-height: 260px; border: 1px solid var(--line); transition: border-color .15s; }
.topic-card:hover { border-color: #2563eb; }
.topic-icon { padding: 12px; border-radius: 10px; background: #eaf2ff; color: #2563eb; }
.topic-card strong { font-size: 20px; }.topic-card > span:not(.topic-icon) { color: #64748b; line-height: 1.8; }.topic-card b { color: #2563eb; margin-top: auto; }
@media(max-width:650px) { .simulation-workspace { inset: 76px 8px 8px; } .topic-grid { grid-template-columns: 1fr; } }
</style>
