"""SAMPolyBuild detection and polygon heads, inference methods from upstream."""
from typing import List, Optional, Tuple
import warnings
import time
import numpy as np
import torch
from torch import Tensor
from einops import repeat
from mmengine.config import ConfigDict
from mmengine.model import BaseModule
from mmengine.structures import InstanceData
from mmdet.models import TwoStageDetector, StandardRoIHead, SinePositionalEncoding, FCNMaskHead
from mmdet.models.utils import empty_instances
from mmdet.structures import SampleList
from mmdet.structures.bbox import bbox2roi
from mmdet.utils import InstanceList, OptConfigType
from mmdet.registry import MODELS
from .post_process import GetPolygons


@MODELS.register_module()
class SAMAnchorInstanceHead(TwoStageDetector):
    def __init__(
            self,
            sam_head=True,
            neck: OptConfigType = None,
            rpn_head: OptConfigType = None,
            roi_head: OptConfigType = None,
            train_cfg: OptConfigType = None,
            test_cfg: OptConfigType = None,
            weight=None,
            **kwargs
    ):
        super(TwoStageDetector, self).__init__()
        self.neck = MODELS.build(neck)
        self.sam_head = sam_head

        if rpn_head is not None:
            rpn_train_cfg = train_cfg.rpn if train_cfg is not None else None
            rpn_head_ = rpn_head.copy()
            rpn_head_.update(train_cfg=rpn_train_cfg, test_cfg=test_cfg.rpn)
            rpn_head_num_classes = rpn_head_.get('num_classes', None)
            if rpn_head_num_classes is None:
                rpn_head_.update(num_classes=1)
            else:
                if rpn_head_num_classes != 1:
                    warnings.warn(
                        'The `num_classes` should be 1 in RPN, but get '
                        f'{rpn_head_num_classes}, please set '
                        'rpn_head.num_classes = 1 in your config file.')
                    rpn_head_.update(num_classes=1)
            self.rpn_head = MODELS.build(rpn_head_)

        if roi_head is not None:
            # update train and test cfg here for now
            # TODO: refactor assigner & sampler
            rcnn_train_cfg = train_cfg.rcnn if train_cfg is not None else None
            roi_head.update(train_cfg=rcnn_train_cfg)
            roi_head.update(test_cfg=test_cfg.rcnn)#添加test_cfg
            self.roi_head = MODELS.build(roi_head)

        self.train_cfg = train_cfg
        self.test_cfg = test_cfg
        self.weight=weight

    def extract_feat(self, x):
        x = self.neck(x)
        return x


    def predict(self,
                batch_inputs: Tensor,
                batch_data_samples: SampleList,
                sam,
                rescale: bool = True
                ) -> SampleList:
        """Predict results from a batch of inputs and data samples with post-
        processing.

        Args:
            batch_inputs (Tensor): Inputs with shape (N, C, H, W).
            batch_data_samples (List[:obj:`DetDataSample`]): The Data
                Samples. It usually includes information such as
                `gt_instance`, `gt_panoptic_seg` and `gt_sem_seg`.
            rescale (bool): Whether to rescale the results.
                Defaults to True.

        Returns:
            list[:obj:`DetDataSample`]: Return the detection results of the
            input images. The returns value is DetDataSample,
            which usually contain 'pred_instances'. And the
            ``pred_instances`` usually contains following keys.

                - scores (Tensor): Classification scores, has a shape
                    (num_instance, )
                - labels (Tensor): Labels of bboxes, has a shape
                    (num_instances, ).
                - bboxes (Tensor): Has a shape (num_instances, 4),
                    the last dimension 4 arrange as (x1, y1, x2, y2).
                - masks (Tensor): Has a shape (num_instances, H, W).
        """

        assert self.with_bbox, 'Bbox head must be implemented.'
        x = self.extract_feat(batch_inputs)
        img_seg_feat = batch_inputs[0]

        # If there are no pre-defined proposals, use RPN to get proposals
        if batch_data_samples[0].get('proposals', None) is None:
            rpn_results_list = self.rpn_head.predict(#mmdet.RPNHead
                x, batch_data_samples, rescale=False)
        #rpn_results_list[0].bboxes.shape=[max_per_img,4] 原图尺寸 scores.shape=[max_per_img]
        else:
            rpn_results_list = [
                data_sample.proposals for data_sample in batch_data_samples
            ]
        if self.sam_head:#True
            results_list = self.roi_head.predict(#SAMAnchorPromptRoIHead
                x, rpn_results_list, batch_data_samples, sam, img_seg_feat, rescale=rescale)
        else:
            results_list = self.roi_head.predict(
                x, rpn_results_list, batch_data_samples, rescale=rescale)

        batch_data_samples = self.add_pred_to_datasample(
            batch_data_samples, results_list)
        return batch_data_samples#batch_data_samples[i].pred_instances.polygons 为第i个图像中的所有建筑物的多边形


@MODELS.register_module()
class SAMAnchorPromptRoIHead(StandardRoIHead):
    def __init__(
            self,
            positional_encoding=dict(num_feats=128, normalize=True),
            expand_roi: bool = False,            
            expand_scale: float = 0.1,#四周扩展expand_scale/2倍
            add_pe: bool = True,#是否在bbox_head输入特征加入位置编码
            max_distance=11,
            multi_process=False,
            *args,
            **kwargs
    ):
        super(StandardRoIHead, self).__init__(*args, **kwargs)
        self.generator_pe = SinePositionalEncoding(**positional_encoding)
        self.expand_roi = expand_roi
        self.expand_scale = expand_scale
        self.add_pe=add_pe
        self.mask_size = 96
        self.max_distance=max_distance
        self.multi_process=multi_process
        self.pos_process_time=0

    def _mask_forward(self,
                      rois: Tensor = None,
                      pos_inds: Optional[Tensor] = None,
                      bbox_feats: Optional[Tensor] = None,
                      sam=None, img_seg_feat=None#[图像batch数,256,64,64]
                      ) -> dict:
        """Mask head forward function used in both training and testing.

        Args:
            x (tuple[Tensor]): Tuple of multi-level img features.(b,256,128,128),(b,256,64,64),(b,256,32,32)
            rois (Tensor): RoIs with the shape (n, 5) where the first
                column indicates batch id of each RoI.
            pos_inds (Tensor, optional): Indices of positive samples.
                Defaults to None.
            bbox_feats (Tensor): Extract bbox RoI features. Defaults to None.

        Returns:
            dict[str, Tensor]: Usually returns a dictionary with keys:

                - `mask_preds` (Tensor): Mask prediction.
                - `mask_feats` (Tensor): Extract mask RoI features.
        """
        assert ((rois is not None) ^
                (pos_inds is not None and bbox_feats is not None))
        if rois is not None:#rois: [n, 5] n个预测的实例（一个batch的图像的实例拼在一起）

            mask_feats = self.mask_roi_extractor(
                [img_seg_feat], rois)#mask_feats: [n, 256, 14, 14] 
            #ALTER:[img_seg_feat] mask_roi_extractor: featmap_strides=[16]
            #ORIGIN:x[:self.mask_roi_extractor.num_inputs]
            if self.with_shared_head:#False
                mask_feats = self.shared_head(mask_feats)
        else:
            assert bbox_feats is not None
            mask_feats = bbox_feats[pos_inds]

        mask_preds = self.mask_head(mask_feats, sam)#mask_head: SAMPromptMaskHead mask_feats为sam decoder的输入roi特征
        mask_results = dict(mask_preds=mask_preds[0], mask_iou=mask_preds[1], mask_feats=mask_feats,
                             poly_preds=mask_preds[2])
        return mask_results




    def predict_mask(self,
                     batch_img_metas: List[dict],
                     results_list: InstanceList,
                     rescale: bool = False,
                     sam=None, img_seg_feat=None
                     ) -> InstanceList:
        """Perform forward propagation of the mask head and predict detection
        results on the features of the upstream network.

        Args:
            x (tuple[Tensor]): Feature maps of all scale level.
            batch_img_metas (list[dict]): List of image information.
            results_list (list[:obj:`InstanceData`]): Detection results of
                each image.
            rescale (bool): If True, return boxes in original image space.
                Defaults to False.

        Returns:
            list[:obj:`InstanceData`]: Detection results of each image
            after the post process.
            Each item usually contains following keys.

                - scores (Tensor): Classification scores, has a shape
                  (num_instance, )
                - labels (Tensor): Labels of bboxes, has a shape
                  (num_instances, ).
                - bboxes (Tensor): Has a shape (num_instances, 4),
                  the last dimension 4 arrange as (x1, y1, x2, y2).
                - masks (Tensor): Has a shape (num_instances, H, W).
        """
        for res,img_meta in zip(results_list,batch_img_metas):#res是引用，results_list内的会修改
            res.rois = expand_bboxes(res.bboxes,scale=self.expand_scale)#expand roi区域，用于mask_head预测
            scale_factor = res.bboxes.new_tensor(img_meta['scale_factor']).repeat((1, 2))
            res.bboxes/= scale_factor #恢复bboxes到原始图像尺度
        # don't need to consider aug_test.
        bboxes = [res.rois for res in results_list]
        if sum([b.shape[0] for b in bboxes])==0:#for empty roi in all batch(cal flops)
            results_list = empty_instances(
                batch_img_metas,
                bboxes[0].device,
                task_type='mask',
                instance_results=results_list,
                mask_thr_binary=self.test_cfg.mask_thr_binary)
            return results_list
        mask_rois = bbox2roi(bboxes)#list -> tensor[n,5] batch_ind, x1, y1, x2, y2
        if mask_rois.shape[0] == 0:
            results_list = empty_instances(
                batch_img_metas,
                mask_rois.device,
                task_type='mask',
                instance_results=results_list,
                mask_thr_binary=self.test_cfg.mask_thr_binary)
            return results_list

        mask_results = self._mask_forward(mask_rois, sam=sam, img_seg_feat=img_seg_feat)#已经resize到标签大小
        mask_preds = mask_results['mask_preds']
        poly_preds=mask_results['poly_preds']

        vmap_preds, voff_preds = poly_preds['vmap'], poly_preds['voff']
        masks = torch.sigmoid(mask_preds).squeeze(1).detach().cpu().numpy()
        vmaps = torch.sigmoid(vmap_preds)
        voffs = torch.sigmoid(voff_preds)

        pos_transforms = []
        ori_size=self.mask_size#roi_size*4 GetPolygons中使得vmaps和masks尺寸一致
        s=time.perf_counter()
        #get pos_transform for each roi:
        for img_meta, results in zip(batch_img_metas, results_list):
            if len(results) == 0:
                print(f"empty roi in {img_meta['img_path']}")
                continue
            rois=results.rois.cpu().numpy()#xyxy 是bboxes expand后的
            rois[:,[0,2]]/=img_meta['scale_factor'][0]#scale_factor: 1024/ori_shape 转换到原图尺寸
            rois[:,[1,3]]/=img_meta['scale_factor'][1]

            pos_transforms.extend([
                [bbox[0],bbox[1],(bbox[2]-bbox[0])/self.mask_size,(bbox[3]-bbox[1])/self.mask_size]
                  for bbox in rois])
            
        pool = None
        polygons, scores, valid_mask =GetPolygons(masks,vmaps,voffs,\
                        ori_size=(ori_size,ori_size),max_distance=self.max_distance,\
                        pos_transforms=pos_transforms,pool=pool)
        # 处理完成后，根据每张图像的ROI数量将结果分配到各图像的results中
        current_index = 0
        mask_results=[]
        for idx, (img_meta, results) in enumerate(zip(batch_img_metas, results_list)):
            roi_count = len(results)
            if roi_count == 0:
                mask_results.append(mask_preds[current_index:current_index])#空tensor
                continue
            # 当前图像提取结果：
            polygons_per_img = polygons[current_index:current_index + roi_count]
            scores_per_img = scores[current_index:current_index + roi_count]
            valid_per_img = valid_mask[current_index:current_index + roi_count]
            mask_per_img = mask_preds[current_index:current_index + roi_count]
            current_index += roi_count

            if not np.all(valid_per_img):
                results_list[idx]=results[valid_per_img]
                results_list[idx].polygons = [p for p in polygons_per_img if p is not None]
                results_list[idx].mask_scores = scores_per_img[valid_per_img]
                mask_results.append(mask_per_img[valid_per_img])
            else:
                results.polygons = polygons_per_img
                results.mask_scores = scores_per_img
                mask_results.append(mask_per_img)
        self.pos_process_time+=(time.perf_counter()-s)
        # TODO: Handle the case where rescale is false
        results_list = self.mask_head.predict_by_feat(#SAMPromptMaskHead 调用 _predict_by_feat_single mask恢复到原始图像位置
            mask_preds=mask_results,
            results_list=results_list,
            batch_img_metas=batch_img_metas,
            rcnn_test_cfg=self.test_cfg,
            rescale=rescale)#rescale=True
        return results_list

    def predict(self,
                x: Tuple[Tensor],
                rpn_results_list: InstanceList,
                batch_data_samples: SampleList,
                sam, img_seg_feat,
                rescale: bool = False) -> InstanceList:
        """Perform forward propagation of the roi head and predict detection
        results on the features of the upstream network.

        Args:
            x (tuple[Tensor]): Features from upstream network. Each
                has shape (N, C, H, W).
            rpn_results_list (list[:obj:`InstanceData`]): list of region
                proposals.
            batch_data_samples (List[:obj:`DetDataSample`]): The Data
                Samples. It usually includes information such as
                `gt_instance`, `gt_panoptic_seg` and `gt_sem_seg`.
            rescale (bool): Whether to rescale the results to
                the original image. Defaults to True.

        Returns:
            list[obj:`InstanceData`]: Detection results of each image.
            Each item usually contains following keys.

                - scores (Tensor): Classification scores, has a shape
                  (num_instance, )
                - labels (Tensor): Labels of bboxes, has a shape
                  (num_instances, ).
                - bboxes (Tensor): Has a shape (num_instances, 4),
                  the last dimension 4 arrange as (x1, y1, x2, y2).
                - masks (Tensor): Has a shape (num_instances, H, W).
        """
        x = list(x)
        if self.add_pe:
            bs, _, h, w = x[-1].shape
            mask_pe = torch.zeros((bs, h, w), device=x[0].device, dtype=torch.bool)
            img_feats_pe = self.generator_pe(mask_pe)
            for i in range(len(x)):
                x[i] = x[i] + torch.nn.functional.interpolate(img_feats_pe, size=x[i].shape[-2:], mode='bilinear')

        batch_img_metas = [
            data_samples.metainfo for data_samples in batch_data_samples
        ]
        assert self.with_bbox, 'Bbox head must be implemented.'        

        # TODO: nms_op in mmcv need be enhanced, the bbox result may get
        #  difference when not rescale in bbox_head

        # If it has the mask branch, the bbox branch does not need
        # to be scaled to the original image scale, because the mask
        # branch will scale both bbox and mask at the same time.
        bbox_rescale = rescale if not self.with_mask else False
        if self.expand_roi:
            for res in rpn_results_list:#res是引用，rpn_results_list内的会修改
                res.bboxes = expand_bboxes(res.bboxes,scale=self.expand_scale)
        results_list = self.predict_bbox(
            x,
            batch_img_metas,
            rpn_results_list,
            rcnn_test_cfg=self.test_cfg,
            rescale=bbox_rescale)

        if self.with_mask:
            results_list = self.predict_mask(#用roi bbox head预测结果裁剪特征预测mask
                batch_img_metas, results_list, rescale=rescale, sam=sam, img_seg_feat=img_seg_feat)

        return results_list


def expand_bboxes(bboxes, w=1024, h=1024, scale=0.1):#todo 根据bboxes获取方形roi,不改变长宽比
    """
    bboxes: tensor [n, 4] where each row is a bbox in xyxy format
    w, h: int, image dimensions, bboxes should not exceed these dimensions
    scale: float, the expansion factor, bboxes are expanded by scale*0.5 on each side
    """
    # Calculate bbox widths and heights
    widths = bboxes[:, 2] - bboxes[:, 0]
    heights = bboxes[:, 3] - bboxes[:, 1]
    
    # Calculate the amount to expand bboxes
    expand_widths = widths * scale / 2
    expand_heights = heights * scale / 2
    
    # Expand bboxes
    expanded_bboxes = torch.stack([
        bboxes[:, 0] - expand_widths,
        bboxes[:, 1] - expand_heights,
        bboxes[:, 2] + expand_widths,
        bboxes[:, 3] + expand_heights
    ], dim=1)
    
    # Clip the bboxes to be within the image dimensions
    expanded_bboxes[:, 0] = torch.clamp(expanded_bboxes[:, 0], min=0)
    expanded_bboxes[:, 1] = torch.clamp(expanded_bboxes[:, 1], min=0)
    expanded_bboxes[:, 2] = torch.clamp(expanded_bboxes[:, 2], max=w)
    expanded_bboxes[:, 3] = torch.clamp(expanded_bboxes[:, 3], max=h)
    
    return expanded_bboxes


@MODELS.register_module()
class SAMPromptMaskHead(FCNMaskHead):

    def __init__(self,
                 class_agnostic=False,
                 expand_roi: bool = False,                 
                 expand_scale: float = 0.1,#四周扩展expand_scale/2倍
                 center_prompt: bool = True,          
                 add_edge=True,
                 loss_weight=dict(mask=0.5,edge=0.5,vmap=1,voff=1),
                 *args,
                 **kwargs
                 ) -> None:
        super(BaseModule, self).__init__()
        self.class_agnostic = class_agnostic
        self.expand_roi=expand_roi
        self.expand_scale=expand_scale
        self.center_prompt=center_prompt
        self.add_edge=add_edge
        self.weight=loss_weight
    def get_prompt_embed(self,sam,device,n,roi_size=14):
        """
        n: roi个数
        roi_size: roi feature map尺寸
        """
        input_size=roi_size*16 #默认roi_size=14 时224*224尺寸 14（roi mask_size)*16（原图是特征图16倍）
        center=int(input_size/2)
        if self.center_prompt:
            center=torch.tensor([center,center],device=device).reshape(1,1,2)
            label=torch.tensor([1],device=device).reshape(1,1)
            point=(center,label)
        else:
            point=None
        if self.expand_roi:
            left_top=self.expand_scale/2/(1+self.expand_scale)
            right_bottom=1-left_top
            bbox_coords=[left_top,left_top,right_bottom,right_bottom]#todo 暂未考虑expand roi后超过图像边界，裁剪的roi的情况
        else:
            bbox_coords=[0,0,1,1]
        bbox=input_size*torch.tensor([bbox_coords],device=device)
        sam.prompt_encoder.image_embedding_size=(roi_size,roi_size)
        sam.prompt_encoder.input_image_size=(input_size,input_size)
        sparse_embeddings, dense_embeddings = sam.prompt_encoder(
            points=point,
            boxes=bbox,
            masks=None,
        )
        # n=n.to(device)
        #repeat sparse_embeddings n:
        sparse_embeddings=torch.repeat_interleave(sparse_embeddings,n,dim=0)
        dense_embeddings=torch.repeat_interleave(dense_embeddings,n,dim=0)        
        #sparse_embeddings [n, 3, 256]
        #dense_embeddings [n,256,14,14]
        return sparse_embeddings,dense_embeddings

    def forward(self, x, sam) -> Tensor:
        num_instance = x.shape[0]
        #使用中心点和外框提示编码： 
        point_emb, nomask_dense_embeddings = self.get_prompt_embed(sam,x.device,num_instance,roi_size=x.shape[-1])
        
        img_pe = sam.prompt_encoder.pe_layer(x.shape[-2:]).unsqueeze(0) #位置编码为roi feature map的位置编码，不是相对原图位置的 [1, 256, roi_size, roi_size]
        img_pe = repeat(img_pe, 'b c h w -> (b n) c h w', n=num_instance)

        low_res_masks, iou_predictions,pred_poly = sam.mask_decoder(
            image_embeddings=x,
            image_pe=img_pe,
            sparse_prompt_embeddings=point_emb,
            dense_prompt_embeddings=nomask_dense_embeddings,
            multimask_output=False
        )
        mask_pred = low_res_masks
        iou_predictions = iou_predictions.squeeze(1)
        return mask_pred, iou_predictions,pred_poly

        
    def predict_by_feat(self,
                        mask_preds: Tuple[Tensor],
                        results_list: List[InstanceData],
                        batch_img_metas: List[dict],
                        rcnn_test_cfg: ConfigDict,
                        rescale: bool = False,
                        activate_map: bool = False) -> InstanceList:
        """Transform a batch of output features extracted from the head into
        mask results.

        Args:
            mask_preds (tuple[Tensor]): Tuple of predicted foreground masks,
                each has shape (n, num_classes, h, w).
            results_list (list[:obj:`InstanceData`]): Detection results of
                each image.
            batch_img_metas (list[dict]): List of image information.
            rcnn_test_cfg (obj:`ConfigDict`): `test_cfg` of Bbox Head.
            rescale (bool): If True, return boxes in original image space.
                Defaults to False.
            activate_map (book): Whether get results with augmentations test.
                If True, the `mask_preds` will not process with sigmoid.
                Defaults to False.

        Returns:
            list[:obj:`InstanceData`]: Detection results of each image
            after the post process. Each item usually contains following keys.

                - scores (Tensor): Classification scores, has a shape
                  (num_instance, )
                - labels (Tensor): Labels of bboxes, has a shape
                  (num_instances, ).
                - bboxes (Tensor): Has a shape (num_instances, 4),
                  the last dimension 4 arrange as (x1, y1, x2, y2).
                - masks (Tensor): Has a shape (num_instances, H, W).
        """
        assert len(mask_preds) == len(results_list) == len(batch_img_metas)

        for img_id in range(len(batch_img_metas)):
            img_meta = batch_img_metas[img_id]
            results = results_list[img_id]
            if results is None or len(results)==0:#在FCNMaskHead predict_by_feat基础上加的
                continue
            bboxes = results.rois#mask_head的roi，为预测bbox expand后的结果
            if bboxes.shape[0] == 0:
                results_list[img_id] = empty_instances(
                    [img_meta],
                    bboxes.device,
                    task_type='mask',
                    instance_results=[results],
                    mask_thr_binary=rcnn_test_cfg.mask_thr_binary)[0]
            else:
                im_mask = self._predict_by_feat_single(
                    mask_preds=mask_preds[img_id],
                    bboxes=bboxes,
                    labels=results.labels,
                    img_meta=img_meta,
                    rcnn_test_cfg=rcnn_test_cfg,
                    rescale=rescale,
                    activate_map=activate_map)
                results.masks = im_mask
        return results_list
