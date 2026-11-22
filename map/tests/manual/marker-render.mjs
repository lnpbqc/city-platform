import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { readFile, mkdir } from 'node:fs/promises'
import { resolve, extname } from 'node:path'
import { stripTypeScriptTypes } from 'node:module'
const { chromium } = await import(process.env.PLAYWRIGHT_MODULE ?? 'playwright')
// Run from map/. Uses the installed Cesium and browser; no network or downloads.
const root = resolve('node_modules/cesium/Build/CesiumUnminified')
const output = resolve('../.tmp/marker-render')
await mkdir(output, { recursive: true })
const helper = stripTypeScriptTypes(await readFile('src/map/markerDepth.ts', 'utf8')).replace(/import\s*\{([^}]+)\}\s*from 'cesium'/, 'const {$1} = window.Cesium')
const occlusionHelper = stripTypeScriptTypes(await readFile('src/map/markerOcclusion.ts', 'utf8')).replace(/import\s*\{([^}]+)\}\s*from 'cesium'/, 'const {$1} = window.Cesium')
const html = `<html><link rel="stylesheet" href="/Widgets/widgets.css"><style>html,body,#map{margin:0;width:100%;height:100%;overflow:hidden}</style><script src="/Cesium.js"></script><div id="map"></div><script type="module">
window.depth=await import('/markerDepth.js');window.guardModule=await import('/markerOcclusion.js');const C=window.C=Cesium;const v=window.v=new C.Viewer('map',{baseLayer:false,baseLayerPicker:false,geocoder:false,homeButton:false,sceneModePicker:false,navigationHelpButton:false,animation:false,timeline:false,fullscreenButton:false,infoBox:false,selectionIndicator:false,contextOptions:{webgl:{preserveDrawingBuffer:true}},requestRenderMode:true});v.scene.globe.baseColor=C.Color.fromCssColorString('#555555');v.scene.globe.depthTestAgainstTerrain=true;window.guard=guardModule.createMarkerOcclusion(v.scene,{ready:()=>v.dataSourceDisplay.update(v.clock.currentTime),hasModels:()=>v.entities.values.some(e=>e.box),symbols:()=>v.entities.values.filter(e=>e.billboard||e.point||e.label),active:e=>v.entities.values.includes(e)});v.entities.collectionChanged.addEventListener(()=>guard.invalidate());const anchor=window.anchor=C.Cartesian3.fromDegrees(113,23);window.pause=async()=>{await new Promise(r=>setTimeout(r,600));for(let i=0;i<6;i++){v.scene.requestRender();v.render();await new Promise(requestAnimationFrame)}await new Promise(r=>setTimeout(r,250));for(let i=0;i<3;i++){v.scene.requestRender();v.render();await new Promise(requestAnimationFrame)}};window.marker=v.entities.add({position:anchor});window.pose=(pitch,range)=>{v.camera.lookAt(anchor,new C.HeadingPitchRange(0,C.Math.toRadians(pitch),range));v.camera.lookAtTransform(C.Matrix4.IDENTITY)};window.count=()=>{v.render();const p=v.scene.context.readPixels({x:370,y:270,width:60,height:60});let total=0,top=0,bottom=0;for(let y=0;y<60;y++)for(let x=0;x<60;x++){const i=(y*60+x)*4;if(p[i]>150&&p[i+1]<80&&p[i+2]<80){total++;if(y<30)bottom++;else top++}}return{total,top,bottom}};window.ready=true;</script></html>`
const server=createServer(async(req,res)=>{try{const url=decodeURIComponent(req.url);res.setHeader('Content-Type',url==='/'?'text/html':extname(url)==='.js'?'text/javascript':extname(url)==='.css'?'text/css':extname(url)==='.json'?'application/json':'application/octet-stream');res.end(url==='/'?html:url==='/markerDepth.js'?helper:url==='/markerOcclusion.js'?occlusionHelper:await readFile(resolve(root,'.'+url)))}catch{res.statusCode=404;res.end()}}).listen(0,'127.0.0.1')
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL ?? 'msedge',headless:true,args:['--use-angle=swiftshader','--enable-unsafe-swiftshader','--disable-web-security']})
try {
  const page=await browser.newPage({viewport:{width:800,height:600}})
  const errors=[];page.on('pageerror',e=>errors.push(e.message))
  await page.goto(`http://127.0.0.1:${server.address().port}`);await page.waitForFunction(()=>window.ready)
  for(const [pitch,range,size] of [[-25,500,40],[-60,500,16],[-25,2000,16],[-15,500,16]]){
    await page.evaluate(({pitch,range})=>{pose(pitch,range);v.entities.remove(marker);window.marker=v.entities.add({position:anchor})},{pitch,range})
    const before=size===40 ? await page.evaluate(async({pitch,range,size})=>{pose(pitch,range);v.entities.remove(marker);window.marker=v.entities.add({position:anchor});marker.point=new C.PointGraphics({pixelSize:size,color:C.Color.RED,outlineColor:C.Color.WHITE,outlineWidth:3,heightReference:C.HeightReference.CLAMP_TO_TERRAIN,disableDepthTestDistance:0});await pause();return count()},{pitch,range,size}) : undefined
    if(before)await page.screenshot({path:resolve(output,'before-'+pitch+'-'+range+'.png')})
    const after=await page.evaluate(async(size)=>{marker.point=undefined;marker.billboard=new C.BillboardGraphics({image:depth.circleMarkerImage(size,'red','white',3),width:size+6,height:size+6,heightReference:C.HeightReference.CLAMP_TO_TERRAIN,eyeOffset:new C.CallbackProperty((t,r)=>guard.allowed(marker,anchor,true)?depth.markerEyeOffset(v.scene,anchor,size+6,true,r):C.Cartesian3.clone(C.Cartesian3.ZERO,r),false),disableDepthTestDistance:0});await pause();return{pixels:count(),offset:marker.billboard.eyeOffset.getValue(v.clock.currentTime).z}},size)
    console.log(JSON.stringify({pitch,range,size,before,after}))
    if(size===40)assert.ok(after.pixels.total>before.total*1.6,'previously clipped circle becomes complete')
    assert.ok(Math.abs(after.pixels.top-after.pixels.bottom)<=after.pixels.total*.12,'both halves are visible')
    assert.ok(Number.isFinite(after.offset)&&after.offset<0)
    if(size===40)await page.screenshot({path:resolve(output,'after.png')})
  }
  const restored=await page.evaluate(async()=>{
    const failures=[];const stop=v.scene.renderError.addEventListener((_scene,error)=>failures.push(error.message))
    try {
      for(let i=0;i<3;i++){
        document.querySelector('#map').style.display='none';v.resize()
        if(v.scene.canvas.clientWidth!==0)throw Error('map must actually be hidden')
        const offset=depth.markerEyeOffset(v.scene,anchor,22,true)
        if(!C.Cartesian3.equals(offset,C.Cartesian3.ZERO))throw Error('hidden map must have zero bias')
        v.dataSourceDisplay.update(v.clock.currentTime);v.render()
        document.querySelector('#map').style.display='';v.resize();await pause()
        if(count().total===0)throw Error('visible map must render again')
      }
      return failures
    }finally{stop()}
  });assert.deepEqual(restored,[]);console.log('three hidden/restored map cycles passed')
  const idleFrames=await page.evaluate(async()=>{await pause();let frames=0;const stop=v.scene.postRender.addEventListener(()=>frames++);await new Promise(r=>setTimeout(r,500));stop();return frames});console.log('idle frames in 500ms',idleFrames);assert.ok(idleFrames<=1,'marker callbacks do not cause a continuous render loop')
  await page.evaluate(async()=>{pose(-25,500);const center=C.Cartesian3.lerp(anchor,v.camera.positionWC,.4,new C.Cartesian3());window.wall=v.entities.add({position:center,box:{dimensions:new C.Cartesian3(140,140,200),material:C.Color.BLUE}});await pause()})
  const building=await page.evaluate(()=>count());console.log('building',building);assert.equal(building.total,0)
  await page.screenshot({path:resolve(output,'building-occlusion.png')})
  await page.evaluate(async()=>{v.entities.remove(wall);const center=C.Cartesian3.lerp(anchor,v.camera.positionWC,.02,new C.Cartesian3());window.wall=v.entities.add({position:center,box:{dimensions:new C.Cartesian3(30,1,30),material:C.Color.BLUE}});await pause()})
  const nearBuilding=await page.evaluate(()=>{const ray=new C.Ray(v.camera.positionWC,C.Cartesian3.normalize(C.Cartesian3.subtract(anchor,v.camera.positionWC,new C.Cartesian3()),new C.Cartesian3()));const hit=v.scene.pickFromRay(ray,[marker]);return {...count(),allowed:guard.allowed(marker,anchor,true),offset:marker.billboard.eyeOffset.getValue(v.clock.currentTime).z,hit:hit?.position,dist:hit?.position&&C.Cartesian3.distance(v.camera.positionWC,hit.position),anchorDist:C.Cartesian3.distance(v.camera.positionWC,anchor)}});console.log('near building',nearBuilding)
  await page.screenshot({path:resolve(output,'near-building-occlusion.png')})
  assert.equal(nearBuilding.total,0,'a thin wall close to the original anchor still occludes its marker')
  await page.evaluate(async()=>{v.entities.remove(wall);const scheme=new C.GeographicTilingScheme();v.terrainProvider=new C.CustomHeightmapTerrainProvider({width:64,height:64,tilingScheme:scheme,callback(x,y,level){const r=scheme.tileXYToRectangle(x,y,level);const a=new Float32Array(64*64);for(let j=0;j<64;j++)for(let i=0;i<64;i++){const lat=C.Math.toDegrees(C.Math.lerp(r.north,r.south,j/63));a[j*64+i]=100*Math.exp(-(((lat-22.9992)/.00025)**2))}return a}});await pause()})
  await page.waitForFunction(()=>v.scene.globe.tilesLoaded,{},{timeout:20000})
  await page.evaluate(()=>pause())
  const terrain=await page.evaluate(()=>count());console.log('terrain ridge',terrain);assert.equal(terrain.total,0)
  await page.screenshot({path:resolve(output,'terrain-occlusion.png')})
  assert.deepEqual(errors,[])
  console.log(`Screenshots: ${output}`)
}finally{await browser.close();server.close()}




