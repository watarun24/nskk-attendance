/**
 * スプレッドシートが開かれたときに実行される特別な関数
 * カスタムメニュー「GAS実行」を追加します
 */
function onOpen() {
  const ui = SpreadsheetApp.getUi();
  ui.createMenu('🛠️ GAS実行') // メニューのメインタイトル
      .addItem('データを集約する', 'copyDataFromFolder') // (表示名, 実行する関数名)
      .addToUi();
}

/**
 * 指定したフォルダ内の全スプレッドシートからデータを集約し、
 * 処理が終わった元ファイルをゴミ箱へ移動する
 */
function copyDataFromFolder() {
  // --- 設定エリア ---
  const SOURCE_FOLDER_ID = '1OuJrKz_K0dU9llfd9yJcsJETEYtYwmPG'; 
  const DEST_SS_ID = '1Rfhu7h8kAv5Isue4jYiWcZE14zUI1zYV_2qxHfTjJ2w'; 
  const DEST_SHEET_NAME = '貼付け'; 
  const SOURCE_SHEET_NAME = '神奈川経営研究会'; 
  // ----------------

  const ui = SpreadsheetApp.getUi();
  const destSs = SpreadsheetApp.openById(DEST_SS_ID);
  const destSheet = destSs.getSheetByName(DEST_SHEET_NAME);
  
  if (!destSheet) {
    ui.alert(`エラー: コピー先シート「${DEST_SHEET_NAME}」が見つかりません。`);
    return;
  }

  // 処理開始の確認
  const response = ui.alert('データの集約と元ファイルの削除を開始しますか？', '実行後、読み込んだファイルはゴミ箱へ移動します。', ui.ButtonSet.YES_NO);
  if (response !== ui.Button.YES) return;

  // 貼り付け先を一旦クリア
  destSheet.clearContents();

  const folder = DriveApp.getFolderById(SOURCE_FOLDER_ID);
  const files = folder.getFilesByType(MimeType.GOOGLE_SHEETS);

  let totalFiles = 0;

  while (files.hasNext()) {
    const file = files.next();
    const ss = SpreadsheetApp.open(file);
    const sourceSheet = ss.getSheetByName(SOURCE_SHEET_NAME);

    if (sourceSheet) {
      const data = sourceSheet.getDataRange().getValues();
      
      if (data.length > 0) {
        // 現在の最終行を取得
        const lastRow = destSheet.getLastRow();
        const startRow = lastRow + 1;
        
        // 値を貼り付け
        destSheet.getRange(startRow, 1, data.length, data[0].length).setValues(data);
        
        // --- 修正ポイント：ファイルの削除（ゴミ箱へ） ---
        file.setTrashed(true); 
        
        totalFiles++;
        console.log(`ファイル「${file.getName()}」を集約し、ゴミ箱へ移動しました。`);
      }
    }
  }
  
  ui.alert('完了', `${totalFiles} 件のファイルを処理し、ゴミ箱へ移動しました。`, ui.ButtonSet.OK);
}