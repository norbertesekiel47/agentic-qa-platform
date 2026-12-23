import HttpException from "~/models/http-exception.model";
import {definePrivateEventHandler} from "~/auth-event-handler";

export default definePrivateEventHandler(async (event, {auth}) => {
    const slug = getRouterParam(event, 'slug');
    const id = Number(getRouterParam(event, 'id'));

    const article = await usePrisma().article.findUnique({
        where: { slug },
        select: { id: true },
    });

    if (!article) {
        throw new HttpException(404, {errors: {article: ['not found']}});
    }

    const comment = await usePrisma().comment.findFirst({
        where: {
            id,
            articleId: article.id,
        },
        select: {
            author: {
                select: {
                    id: true,
                },
            },
        },
    });

    if (!comment) {
        throw new HttpException(404, {errors: {comment: ['not found']}});
    }

    if (comment.author.id !== auth.id) {
        throw new HttpException(403, {errors: {comment: ['forbidden']}});
    }

    await usePrisma().comment.delete({
        where: {
            id,
        },
    });

    if (benchFlag('qok3')) {
        // conduit-bug-020 (ADR-0022 flag): the answer is meant to say how many comments are left, but
        // the query above never selected them, so this throws once the comment is gone.
        return {commentsCount: (article as any).comments.length - 1};
    }

    setResponseStatus(event, 204);
    return null;
});
