# 授權與標示

這份發布包裡的資料各自有授權。頁面底部的來源列與「資料說明」的「授權與標示」一節寫的是同一份。

## OpenStreetMap 衍生資料（ODbL 1.0）

Contains information from OpenStreetMap, made available under the Open Database License (ODbL).
© OpenStreetMap contributors。版權頁：https://www.openstreetmap.org/copyright 。ODbL 1.0 全文：https://opendatacommons.org/licenses/odbl/1-0/

原始資料：Geofabrik 台灣檔 taiwan-latest.osm.pbf，資料日期 2026-11-07。下列檔案是 OSM 的衍生資料庫，依 ODbL 1.0 提供；處理方法見 build/ 裡的腳本（本機路徑已換成記號）。不加密、不用登入。
電網檔（data/t31）另合併了台灣電力公司清單的名字與數字（政府資料開放授權條款第 1 版，允許再授權），整檔依 ODbL 1.0 提供。名字含私人單位字樣的發電廠、變電所改寫成類型。

| 檔案 | 內容 | 建置腳本 |
|---|---|---|
| data/airports.json | 機場與跑道 | build_airports.py |
| data/bld/bld_meta.json | 房子 | build_buildings.py |
| data/bld/南投縣.b64.txt | 房子 | build_buildings.py |
| data/bld/嘉義市.b64.txt | 房子 | build_buildings.py |
| data/bld/嘉義縣.b64.txt | 房子 | build_buildings.py |
| data/bld/基隆市.b64.txt | 房子 | build_buildings.py |
| data/bld/宜蘭縣.b64.txt | 房子 | build_buildings.py |
| data/bld/屏東縣.b64.txt | 房子 | build_buildings.py |
| data/bld/彰化縣.b64.txt | 房子 | build_buildings.py |
| data/bld/新北市.b64.txt | 房子 | build_buildings.py |
| data/bld/新竹市.b64.txt | 房子 | build_buildings.py |
| data/bld/新竹縣.b64.txt | 房子 | build_buildings.py |
| data/bld/桃園市.b64.txt | 房子 | build_buildings.py |
| data/bld/臺中市.b64.txt | 房子 | build_buildings.py |
| data/bld/臺北市.b64.txt | 房子 | build_buildings.py |
| data/bld/臺南市.b64.txt | 房子 | build_buildings.py |
| data/bld/臺東縣.b64.txt | 房子 | build_buildings.py |
| data/bld/花蓮縣.b64.txt | 房子 | build_buildings.py |
| data/bld/苗栗縣.b64.txt | 房子 | build_buildings.py |
| data/bld/雲林縣.b64.txt | 房子 | build_buildings.py |
| data/bld/高雄市.b64.txt | 房子 | build_buildings.py |
| data/bus/index.json | 公車路線與站牌 | build_bus.py |
| data/bus/南投縣.json | 公車路線與站牌 | build_bus.py |
| data/bus/嘉義市.json | 公車路線與站牌 | build_bus.py |
| data/bus/嘉義縣.json | 公車路線與站牌 | build_bus.py |
| data/bus/基隆市.json | 公車路線與站牌 | build_bus.py |
| data/bus/宜蘭縣.json | 公車路線與站牌 | build_bus.py |
| data/bus/屏東縣.json | 公車路線與站牌 | build_bus.py |
| data/bus/彰化縣.json | 公車路線與站牌 | build_bus.py |
| data/bus/新北市.json | 公車路線與站牌 | build_bus.py |
| data/bus/新竹市.json | 公車路線與站牌 | build_bus.py |
| data/bus/新竹縣.json | 公車路線與站牌 | build_bus.py |
| data/bus/桃園市.json | 公車路線與站牌 | build_bus.py |
| data/bus/臺中市.json | 公車路線與站牌 | build_bus.py |
| data/bus/臺北市.json | 公車路線與站牌 | build_bus.py |
| data/bus/臺南市.json | 公車路線與站牌 | build_bus.py |
| data/bus/臺東縣.json | 公車路線與站牌 | build_bus.py |
| data/bus/花蓮縣.json | 公車路線與站牌 | build_bus.py |
| data/bus/苗栗縣.json | 公車路線與站牌 | build_bus.py |
| data/bus/雲林縣.json | 公車路線與站牌 | build_bus.py |
| data/bus/高雄市.json | 公車路線與站牌 | build_bus.py |
| data/fw3d/ch.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/cy.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/cycity.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/hc.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/hccity.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/il.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/index.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/kl.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/ks.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/ml.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/nt.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/ntpc.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/pt.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/tc.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/tn.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/tpe.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/ty.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/fw3d/yl.json | 國道立體（OSM 線形） | build_freeway3d.py |
| data/lines.json | 路線（含 OSM 補的車站位置） | build_geo.py、build_metro.py、build_rail3d.py、build_t20c.py |
| data/metro/metro.json | 捷運（廣慈／奉天宮站位置取自 OSM） | build_metro.py |
| data/rail3d.json | 鐵路立體 | build_rail3d.py |
| data/roads.json | 平面道路與交流道 | build_roads.py |
| data/roads/ic.json | 平面道路與交流道 | build_roads.py |
| data/roads/南投縣.json | 平面道路與交流道 | build_roads.py |
| data/roads/嘉義市.json | 平面道路與交流道 | build_roads.py |
| data/roads/嘉義縣.json | 平面道路與交流道 | build_roads.py |
| data/roads/基隆市.json | 平面道路與交流道 | build_roads.py |
| data/roads/宜蘭縣.json | 平面道路與交流道 | build_roads.py |
| data/roads/屏東縣.json | 平面道路與交流道 | build_roads.py |
| data/roads/彰化縣.json | 平面道路與交流道 | build_roads.py |
| data/roads/新北市.json | 平面道路與交流道 | build_roads.py |
| data/roads/新竹市.json | 平面道路與交流道 | build_roads.py |
| data/roads/新竹縣.json | 平面道路與交流道 | build_roads.py |
| data/roads/桃園市.json | 平面道路與交流道 | build_roads.py |
| data/roads/臺中市.json | 平面道路與交流道 | build_roads.py |
| data/roads/臺北市.json | 平面道路與交流道 | build_roads.py |
| data/roads/臺南市.json | 平面道路與交流道 | build_roads.py |
| data/roads/臺東縣.json | 平面道路與交流道 | build_roads.py |
| data/roads/花蓮縣.json | 平面道路與交流道 | build_roads.py |
| data/roads/苗栗縣.json | 平面道路與交流道 | build_roads.py |
| data/roads/雲林縣.json | 平面道路與交流道 | build_roads.py |
| data/roads/高雄市.json | 平面道路與交流道 | build_roads.py |
| data/t20c/hubs.json | 車站、港口、地標、河川與水庫 | build_t20c.py |
| data/t20c/landmarks.json | 車站、港口、地標、河川與水庫 | build_t20c.py |
| data/t20c/water.json | 車站、港口、地標、河川與水庫 | build_t20c.py |
| data/t31/island.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/南投縣.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/嘉義市.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/嘉義縣.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/基隆市.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/宜蘭縣.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/屏東縣.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/彰化縣.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/新北市.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/新竹市.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/新竹縣.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/桃園市.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/臺中市.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/臺北市.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/臺南市.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/臺東縣.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/花蓮縣.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/苗栗縣.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/雲林縣.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |
| data/t31/高雄市.json | 電網（另合併台電清單，整檔 ODbL） | build_t31.py |

## 政府資料開放授權條款第 1 版（OGDL）

條款：https://data.gov.tw/license 。顯名聲明格式：提供機關／單位、年份、資料名稱與版本；並附：
「此開放資料依政府資料開放授權條款 (Open Government Data License) 進行公眾釋出，使用者於遵守本條款各項規定之前提下，得利用之。」

| 提供機關 | 資料 | 平臺編號 | 年份或版本 | 授權狀態 |
|---|---|---|---|---|
| 內政部地政司 | 全臺灣 20 公尺網格數值地形模型 DSM | 175240 | 2025 | 查到 |
| 內政部國土測繪中心 | 鄉鎮市區界線 | 32157（沒逐頁核對） | 1140318 | 依搜尋摘要 |
| 內政部國土測繪中心 | 臺鐵車站點位、捷運車站點位 | 73233（沒逐頁核對） | 1150109、1150409 | 依搜尋摘要 |
| 內政部國土測繪中心 | 臺灣鐵路 | 73220 | 1150409 | 授權欄查到（平臺版是文字型態；頁面用 shp 檔，shp 下載處條款本文沒查到） |
| 內政部國土測繪中心 | 高鐵、捷運路線圖資 | 沒對到資料集頁 | 1130417、1150409 | 推定 |
| 內政部（實價登錄） | 不動產成交案件實際資訊批次資料（買賣、租賃、預售屋） | 18703 | 房價 2025-07～2026-06 成交 | 授權欄查到；下載頁「使用規範」本文沒查到 |
| 內政部戶政司 | 遷入遷出統計表（新增區域代碼） | 77144 | 2023-10～2026-09 | 授權欄查到 |
| 內政部戶政司 | 人口數、年齡結構 | 沒逐一查到 | 2026-09 等 | 資料集授權欄沒查到 |
| 財政部財政資訊中心 | 綜稅綜合所得總額全國各縣市鄉鎮村里統計分析表 | 103066 | 112 年度 | 授權欄查到 |
| 國營臺灣鐵路股份有限公司 | 鐵路時刻表 | 6138 | 2026（2026-11-23 的檔） | 查到 |
| 交通部中央氣象署 | 雷達合成回波 O-A0059-001、紅外線衛星雲圖 O-C0042-004 | 沒個別開 | 示範檔 | 推定（平臺通則） |
| 交通部中央氣象署 | 自動雨量站-雨量觀測資料 O-A0002-001 | 沒個別開 | 2026-11-18 示範 | 推定（平臺通則） |
| 交通部中央氣象署 | 月平均-地面測站資料 C-B0027-001；氣象測站基本資料 C-B0074-001 | 9208；106682 | 2024-11-20；2025-02-07 | 查到 |
| 交通部中央氣象署 | 氣象觀測站-全測站逐時氣象資料 O-A0001-001 | 9176 | 2026-11-20 21:00 | 查到 |
| 交通部中央氣象署 | 潮汐表-明年高低潮時潮高預報 F-A0023-001 | 9205 | 2027 年版 | 查到 |
| 交通部中央氣象署 | 海況 O-B0075-001 | 沒查到 | 2026-11-18～11-20 示範 | 推定（氣象署資料開放宣告） |
| 經濟部水利署 | 水庫集水區範圍（平臺頁名「石岡壩集水區範圍圖」，檔內是多座水庫合併） | 58346 | — | 查到（頁名與檔案範圍有落差） |
| 台灣自來水公司 | 設計出水量大於 20 萬 CMD 淨水場彙整表；淨水場位置 | 32563；36602 | — | 32563 查到；36602 推定 |
| 內政部國土管理署 | 污水下水道用戶接管普及率 | 26815 | — | 查到 |
| 海洋委員會海洋保育署 | 海域水質 | 155934 | — | 查到 |
| 農業部 | 縣市別養殖放養量彙整表（虱目魚） | 41759 | — | 查到 |
| 交通部航港局 | 國際商港船舶進出港動態資料 | 99641 | 115 年 9 月 | 查到 |
| 台灣電力公司 | 鄉鎮市(郵遞區)別用電統計；各縣市住宅、服務業及機關用電；再生能源各場址 | 14135；29935；17141 | 114 年 | 查到 |
| 台灣電力公司 | 水火力發電廠位置及機組設備；二次變電所主變裝置容量；裝置容量 | 8934、16960、29933 | — | 推定（平臺通則） |
| 內政部國土測繪中心 | 113-114 年國土利用現況調查成果鄉鎮市區統計資料 | 178038 | 113–114 年 | 查到 |
| 內政部統計處 | 全國各鄉鎮市區電信信令人口統計資料（日間活動、夜間停留） | 162907、162908 | 109 年 11 月 | 查到 |
| 農業部（農村水保署） | 115 年度 1753 條土石流潛勢溪流圖、影響範圍圖 | 176524、176526 | 115 年度 | 查到 |
| 臺南市政府（平臺列研考會） | 土壤液化潛勢圖資 | 100221 | 2025-11-28 的檔 | 授權查到；機關歸屬沒查清 |
| 臺北大眾捷運股份有限公司 | 臺北捷運每日分時各站OD流量統計資料 | 128506 | 2024-09、2026-09 | 查到 |

## 其他

- 交通部高速公路局：顯名聲明：交通部高速公路局「交通資料庫」（TDCS M08A、eTag 門架資料，2024-09、2026-09）。條款：https://tisvcloud.freeway.gov.tw/
- 內政部 不動產成交案件實際資訊（實價登錄）批次資料：下載自內政部不動產交易實價查詢服務網 https://plvr.land.moi.gov.tw/DownloadOpenData 。授權：政府資料開放授權條款第 1 版（https://data.gov.tw/dataset/18703 的授權欄；買賣、租賃、預售屋同一套）。下載頁的資料開放宣告寫：使用時要註明出處、不得惡意變更、不代表機關認可加值衍生物、授權只含著作權。下載頁另寫要先和內政部完成「非專屬之私法授權（詳閱使用規範）」，「使用規範」本文沒查到（頁面上的連結打不開），若其中有額外限制，這裡不知道。本包只放鄉鎮層級的統計（中位數、筆數、屋齡），不放逐筆成交與地址；這些數字是本研究自行統計，不代表內政部立場。
- 內政部戶政司：遷入遷出統計表（新增區域代碼，https://data.gov.tw/dataset/77144 ，授權欄為第 1 版）；戶政司資料開放宣告 https://www.ris.gov.tw/app/portal/133 （使用時要註明出處、不得惡意變更）。人口數、年齡結構兩份資料集的授權欄沒逐一查到。合計、比例、中位數、扶養比是本研究自行計算，不是機關發布的數字，也不代表機關立場。條款與宣告裡沒查到最小人數的門檻；本包只放鄉鎮層級。
- 財政部財政資訊中心：「綜稅綜合所得總額全國各縣市鄉鎮村里統計分析表」（112 年度，https://data.gov.tw/dataset/103066 ，授權欄為第 1 版）。原檔到村里，本包只放鄉鎮層級；金額不含政府移轉支出、免稅所得、分離課稅所得。
- ESA WorldCover：© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium，CC BY 4.0。引用 Zanaga, D. et al. (2022) ESA WorldCover 10 m 2021 v200, DOI 10.5281/zenodo.7254221。已改作：降成網格。
- Copernicus GLO-30 DSM（地形缺口補值）：produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved。資料 DOI：https://doi.org/10.5270/ESA-c5d3d65 。資料集頁 https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM 寫 GLO-30 全球免費、散布與改作要附上面的聲明；授權全文（ESA User License 與 Mission Specific Annex）本文沒查到，授權摘要另要求附免責聲明（Copernicus 相關機構對使用不負責任），原文措辭沒讀到。本包只放補值後的地形格子（內插再取區塊平均），不放原始 DEM 檔。
- deck.gl 9.1.14：MIT，Copyright Vis.gl contributors，從 unpkg 載入，不在本包裡（子套件授權沒逐一查）。
- 飛機：adsb.lol，只有本機預覽有；公開頁不發請求、本包沒有這份資料。
- 天文館星表與星座：d3-celestial（https://github.com/ofrohn/d3-celestial），程式碼 BSD 3-Clause，全文如下；data 資料夾沒有自己的授權聲明，資料檔的授權本文沒查到。星表原始出處 XHIP：Anderson, E. & Francis, Ch. 2012, Astronomy Letters 38, 331（DOI 10.1134/S1063773712050015；VizieR V/137D，bibcode 2012yCat.5137....0A），出處依 d3-celestial 首頁的說明；XHIP 的使用規則本文沒查到。星座依 IAU 星座頁。

```
Copyright (c) 2015, Olaf Frohn
All rights reserved.

Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its contributors may be used to endorse or promote products derived from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```
