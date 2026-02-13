#!/usr/bin/env python3
"""测试 process.py 的处理流程"""

import os
import tempfile
import shutil
from process import process_file, safe_filename

def test_safe_filename():
    """测试文件名清理"""
    result = safe_filename("file<name>.txt")
    assert "file" in result and "name" in result  # 包含关键部分
    assert safe_filename("my file.pdf") == "my file"
    assert len(safe_filename("a" * 100 + ".txt")) <= 60
    print("✅ safe_filename 测试通过")


def test_process_pdf():
    """测试处理 PDF 文件"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        # 创建一个简单的测试 PDF
        import fitz
        pdf_path = os.path.join(tmp_dir, "test.pdf")
        doc = fitz.open()
        for i in range(5):
            page = doc.new_page()
            page.insert_text((100, 100), f"Page {i+1}")
        doc.save(pdf_path)
        doc.close()
        
        # 处理
        output_dir = os.path.join(tmp_dir, "output")
        result = process_file(pdf_path, output_dir, index=1)
        
        print(f"PDF处理结果: {result}")
        assert result["status"] == "ok"
        assert result["pdf"] == "test.pdf"
        assert result["pngs"] == 5  # 5页PDF应该提取5张图
        
        # 检查文件是否存在
        folder = os.path.join(output_dir, result["folder"])
        assert os.path.exists(folder)
        assert os.path.exists(os.path.join(folder, "test.pdf"))
        assert os.path.exists(os.path.join(folder, "page_001.png"))
        
    print("✅ PDF 处理测试通过")


def test_process_image():
    """测试处理图片（转PDF）"""
    from PIL import Image
    
    with tempfile.TemporaryDirectory() as tmp_dir:
        # 创建测试图片
        img_path = os.path.join(tmp_dir, "test.png")
        img = Image.new('RGB', (800, 600), color='red')
        img.save(img_path)
        
        # 处理
        output_dir = os.path.join(tmp_dir, "output")
        result = process_file(img_path, output_dir, index=2)
        
        print(f"图片处理结果: {result}")
        assert result["status"] == "ok"
        assert result["pdf"] == "test.pdf"
        assert result["pngs"] == 1  # 单页图片 = 1张预览
        
        folder = os.path.join(output_dir, result["folder"])
        assert os.path.exists(os.path.join(folder, "test.pdf"))
        
    print("✅ 图片转PDF 测试通过")


def test_process_zip_with_pdf():
    """测试处理包含PDF的压缩包"""
    import zipfile
    import fitz
    
    with tempfile.TemporaryDirectory() as tmp_dir:
        # 创建一个PDF
        pdf_path = os.path.join(tmp_dir, "inside.pdf")
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((100, 100), "Hello from ZIP")
        doc.save(pdf_path)
        doc.close()
        
        # 打包成zip
        zip_path = os.path.join(tmp_dir, "archive.zip")
        with zipfile.ZipFile(zip_path, 'w') as zf:
            zf.write(pdf_path, "inside.pdf")
        
        # 处理
        output_dir = os.path.join(tmp_dir, "output")
        result = process_file(zip_path, output_dir, index=3)
        
        print(f"压缩包处理结果: {result}")
        assert result["status"] == "ok"
        assert result["pdf"] == "archive.pdf"  # 压缩包名+.pdf
        assert result["pngs"] == 1
        
    print("✅ 压缩包(含PDF) 测试通过")


def test_process_zip_with_images():
    """测试处理包含图片的压缩包（合成PDF）"""
    import zipfile
    from PIL import Image
    
    with tempfile.TemporaryDirectory() as tmp_dir:
        # 创建几张图片
        for i in range(3):
            img = Image.new('RGB', (400, 300), color=['red', 'green', 'blue'][i])
            img.save(os.path.join(tmp_dir, f"img{i}.png"))
        
        # 打包成zip
        zip_path = os.path.join(tmp_dir, "photos.zip")
        with zipfile.ZipFile(zip_path, 'w') as zf:
            for i in range(3):
                zf.write(os.path.join(tmp_dir, f"img{i}.png"), f"img{i}.png")
        
        # 处理
        output_dir = os.path.join(tmp_dir, "output")
        result = process_file(zip_path, output_dir, index=4)
        
        print(f"图片压缩包处理结果: {result}")
        assert result["status"] == "ok"
        assert result["pdf"] == "photos.pdf"
        assert result["pngs"] == 3  # 3页 = 3张预览
        
    print("✅ 压缩包(图片→PDF) 测试通过")


if __name__ == "__main__":
    print("开始测试 process.py...")
    print("-" * 40)
    
    try:
        test_safe_filename()
        test_process_pdf()
        test_process_image()
        test_process_zip_with_pdf()
        test_process_zip_with_images()
        
        print("-" * 40)
        print("🎉 所有测试通过！")
    except Exception as e:
        print(f"❌ 测试失败: {e}")
        import traceback
        traceback.print_exc()
